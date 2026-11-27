"""The full screen's instruments without a screen, a network or the real computer: the numbers read from /proc and
/sys as Linux writes them, the weather and the market from answers as the services give them, the music from a bus,
what Claude does from a chat's record, and the panels drawn at any size from whatever is there."""

import io
import json
import os
import sys
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtGui import QImage, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from voice_console import instruments as i  # noqa: E402
from voice_console import scene  # noqa: E402
from voice_console.instruments_view import (Claude, InstrumentsView, ShelfApp, chosen_places, price, rate,  # noqa: E402
                                             strip_items)
from voice_console.routines import FAULT, OFF, RUNNING, WAITING, Routine  # noqa: E402

app = QApplication.instance() or QApplication([])

ROUTINES = [Routine("morning", "Morning report", RUNNING, "daily 05:00", time.time() + 86000, time.time() - 130, "",
                    "", "local_a", None, None),
            Routine("worker", "Keep the worker alive", FAULT, "hourly at :17", time.time() + 1200, None,
                    "You've hit your 5-hour limit", "", "local_b", time.time() - 3000, False),
            Routine("weekly", "Weekly look at the disks, with a long name that has to be cut", WAITING,
                    "Mondays 11:00", time.time() + 3 * 86400, None, "", "", None, None, None),
            Routine("posts", "Posts", OFF, "every 15 minutes", None, None, "Turned off in the Claude app", "", None,
                    None, None)]

STAT = "cpu  {user} 0 {system} {idle} 0 0 0 0 0 0\ncpu0 1 1 1 1\n"
MEMINFO = "MemTotal:       32000000 kB\nMemFree:  1000 kB\nMemAvailable:   20000000 kB\n"
NET = ("Inter-|   Receive  |  Transmit\n face |bytes    packets\n"
       "    lo: {lo} 0 0 0 0 0 0 0 {lo} 0 0 0 0 0 0 0\n"
       "enp5s0: {down} 0 0 0 0 0 0 0 {up} 0 0 0 0 0 0 0\n"
       "docker0: 999999 0 0 0 0 0 0 0 999999 0 0 0 0 0 0 0\n")


class Computer(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def write_proc(self, user, idle, down, up):
        proc = self.root / "proc"
        (proc / "net").mkdir(parents=True, exist_ok=True)
        (proc / "stat").write_text(STAT.format(user=user, system=0, idle=idle))
        (proc / "meminfo").write_text(MEMINFO)
        (proc / "net" / "dev").write_text(NET.format(lo=5, down=down, up=up))
        (proc / "uptime").write_text("3600.5 100.0\n")
        return proc

    @unittest.skipUnless(sys.platform.startswith("linux"), "reads /proc; Windows asks the system (psutil)")
    def test_the_load_and_the_network_are_told_from_the_look_before(self):
        sensor = self.root / "hwmon" / "hwmon0"
        sensor.mkdir(parents=True)
        (sensor / "name").write_text("k10temp\n")
        (sensor / "temp1_label").write_text("Tctl\n")
        (sensor / "temp1_input").write_text("55375\n")
        cards = i.CardWatch(spawn=lambda command: self.fail("no nvidia-smi in a test"))
        cards.cards = {1: i.Card("RTX 3060", 0.06, 58.0), 0: i.Card("GTX 1660 SUPER", 0.0, 30.0)}
        moments = [100.0]
        watch = i.ComputerWatch(proc=self.write_proc(100, 900, 1000, 500), hwmon=self.root / "hwmon",
                                home=self.root, cards=cards, clock=lambda: moments[0])
        first = watch.look()
        self.assertIsNone(first.cpu)  # nothing to tell it from yet
        self.write_proc(400, 1600, 3001000, 1000500)
        moments[0] = 102.0
        second = watch.look()
        self.assertAlmostEqual(second.cpu, 0.3)  # 300 busy of 1000
        self.assertEqual(second.cpu_temperature, 55.375)
        self.assertEqual([c.name for c in second.cards], ["GTX 1660 SUPER", "RTX 3060"])  # by the cards' index
        self.assertEqual(second.memory, (12000000 * 1024, 32000000 * 1024))
        self.assertEqual((second.down, second.up), (1500000.0, 500000.0))  # the virtual ones left out
        self.assertEqual(second.downs, [1500000.0])
        self.assertEqual(second.uptime, 3600.5)
        self.assertIsNotNone(second.disk)

    def test_nvidia_smi_lines(self):
        self.assertEqual(i.nvidia_line("0, NVIDIA GeForce GTX 1660 SUPER, 7, 41"),
                         (0, i.Card("GTX 1660 SUPER", 0.07, 41.0)))
        self.assertEqual(i.nvidia_line("1, NVIDIA RTX A2000, [N/A], 50")[1].load, None)
        self.assertIsNone(i.nvidia_line("garbage"))

    def test_the_cards_watch_reads_its_report_and_ends_it(self):
        class Report:
            def __init__(self):
                self.stdout = io.StringIO("0, NVIDIA GeForce RTX 3060, 12, 52\n")
                self.ended = False

            def poll(self):
                return 0 if self.ended else None

            def terminate(self):
                self.ended = True

            def wait(self, timeout=None):
                return 0

        reports = []
        watch = i.CardWatch(spawn=lambda command: reports.append(Report()) or reports[-1])
        watch.start()
        deadline = time.monotonic() + 2
        while not watch.cards and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(watch.cards[0].name, "RTX 3060")
        watch.stop()
        self.assertTrue(reports[0].ended)


class WindowsComputer(unittest.TestCase):
    def test_the_same_numbers_from_windows_own_counters(self):
        from types import SimpleNamespace

        class Times(tuple):
            @property
            def idle(self):
                return self[1]

        clock = [100.0]
        state = {"times": Times((10.0, 90.0)), "recv": 1000, "sent": 500}
        psutil = SimpleNamespace(
            cpu_times=lambda: state["times"],
            virtual_memory=lambda: SimpleNamespace(total=16 * 2**30, available=10 * 2**30),
            net_io_counters=lambda: SimpleNamespace(bytes_recv=state["recv"], bytes_sent=state["sent"]),
            boot_time=lambda: time.time() - 3600)

        class Cards:
            cards = {}

        watch = i.ComputerWatch(cards=Cards(), clock=lambda: clock[0])
        first = watch._look_windows(psutil)
        self.assertIsNone(first.cpu)  # told from the look before: none yet
        self.assertEqual(first.memory, (6 * 2**30, 16 * 2**30))
        self.assertAlmostEqual(first.uptime, 3600, delta=5)
        clock[0] += 1.0
        state["times"] = Times((40.0, 160.0))  # 30 busy of 100 more
        state["recv"], state["sent"] = 3000, 600
        second = watch._look_windows(psutil)
        self.assertAlmostEqual(second.cpu, 0.30)
        self.assertEqual((second.down, second.up), (2000.0, 100.0))
        self.assertEqual(second.downs, [2000.0])


class WindowsMusic(unittest.TestCase):
    def test_what_windows_says_is_playing(self):
        import datetime as dt
        from types import SimpleNamespace

        async def properties():
            return SimpleNamespace(title="Mix 07", artist="Trance AutoDJ", album_artist="")

        timeline = SimpleNamespace(position=dt.timedelta(seconds=100), end_time=dt.timedelta(seconds=425),
                                   last_updated_time=dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=5))
        status = [4]
        session = SimpleNamespace(try_get_media_properties_async=properties,
                                  get_playback_info=lambda: SimpleNamespace(playback_status=status[0]),
                                  get_timeline_properties=lambda: timeline)
        manager = SimpleNamespace(get_current_session=lambda: session)
        played = i.windows_music(manager)
        self.assertEqual((played.title, played.artist, played.length, played.playing),
                         ("Mix 07", "Trance AutoDJ", 425.0, True))
        self.assertAlmostEqual(played.position, 105.0, delta=1.0)  # moved on since Windows last said
        status[0] = 5  # paused: where it stopped
        self.assertEqual(i.windows_music(manager).position, 100.0)
        timeline.end_time = dt.timedelta(0)  # a live stream: no length
        self.assertIsNone(i.windows_music(manager).length)
        self.assertIsNone(i.windows_music(SimpleNamespace(get_current_session=lambda: None)))  # nothing playing


class Services(unittest.TestCase):
    def test_the_weather_of_a_city_found_once(self):
        asked = []

        def fetch(url):
            asked.append(url)
            if "geocoding" in url:
                return {"results": [{"name": "Lisbon", "latitude": 38.7, "longitude": -9.1}]}
            return {"current": {"temperature_2m": 17.7, "weather_code": 61, "wind_speed_10m": 8.1},
                    "daily": {"time": ["2026-11-02", "2026-11-03", "2026-11-04", "2026-11-05"],
                              "temperature_2m_max": [18, 20.6, 19.1, 17.5], "weather_code": [2, 95, 2, 3]}}

        places = {}
        told = i.weather("lisbon", fetch, places)
        self.assertEqual((told.city, told.temperature, told.words), ("Lisbon", 17.7, "Light rain"))
        self.assertEqual(told.days[0], ("Tue", 20.6, 95))
        i.weather("lisbon", fetch, places)
        self.assertEqual(sum("geocoding" in url for url in asked), 1)
        self.assertIsNone(i.weather("Nowhere", lambda url: {"results": []}, {}))

    def test_the_market_from_binance_else_mexc_whose_change_is_a_share(self):
        def binance(url):
            if "ticker" in url:
                return {"lastPrice": "76998.01", "priceChangePercent": "-0.906"}
            return [[0, 0, 0, 0, str(70000 + n)] for n in range(24)]

        told = i.market("BTCUSDT", binance)
        self.assertEqual((told.price, told.change, len(told.history)), (76998.01, -0.906, 24))

        def mexc_only(url):
            if "binance" in url:
                raise OSError("refused")
            if "ticker" in url:
                return {"lastPrice": "76999.62", "priceChangePercent": "-0.009"}
            return [[0, 0, 0, 0, "1"]] * 24

        self.assertAlmostEqual(i.market("BTCUSDT", mexc_only).change, -0.9)
        self.assertIsNone(i.market("BTCUSDT", lambda url: (_ for _ in ()).throw(OSError("offline"))))

    def test_the_music_playing_before_the_one_paused_and_a_refusing_player_left_out(self):
        class Bus:
            def call(self, destination, path, interface, member, signature="", body=(), seconds=10):
                if member == "ListNames":
                    return (["org.mpris.MediaPlayer2.paused", "org.mpris.MediaPlayer2.sandboxed",
                             "org.mpris.MediaPlayer2.playing", ":1.5"],)
                if destination.endswith("sandboxed"):
                    raise RuntimeError("AccessDenied")
                playing = destination.endswith(".playing")
                return ({"PlaybackStatus": "Playing" if playing else "Paused", "Position": 161_000_000,
                         "Metadata": {"xesam:title": "Mix 07" if playing else "Other",
                                      "xesam:artist": ["Trance AutoDJ"], "mpris:length": 425_000_000}},)

        told = i.music(Bus())
        self.assertEqual((told.title, told.artist, told.position, told.length, told.playing),
                         ("Mix 07", "Trance AutoDJ", 161.0, 425.0, True))
        self.assertIsNone(i.music(None))


class ClaudeAtWork(unittest.TestCase):
    def record(self, entries):
        tmp = tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False, encoding="utf-8")
        self.addCleanup(os.unlink, tmp.name)
        for entry in entries:
            tmp.write(json.dumps(entry) + "\n")
        tmp.close()
        return Path(tmp.name)

    @staticmethod
    def tool(tool_id, name, data, at="2026-11-02T19:16:21.915Z"):
        return {"type": "assistant", "timestamp": at, "message": {"role": "assistant", "stop_reason": "tool_use",
                "content": [{"type": "tool_use", "id": tool_id, "name": name, "input": data}]}}

    @staticmethod
    def result(tool_id):
        return {"type": "user", "message": {"role": "user", "content": [{"type": "tool_result",
                                                                          "tool_use_id": tool_id}]}}

    def test_working_on_a_tool_its_last_ones_and_then_waiting(self):
        entries = [{"type": "user", "message": {"role": "user", "content": "go"}},
                   self.tool("a", "Read", {"file_path": "/x/scene.py"}), self.result("a"),
                   self.tool("q", "TodoWrite", {}), self.result("q"),
                   {"type": "assistant", "isSidechain": True, "message": {"content": [
                       {"type": "tool_use", "id": "s", "name": "Grep", "input": {"pattern": "helper's"}}]}},
                   self.tool("b", "Edit", {"file_path": "/x/welcome.py"}), self.result("b"),
                   self.tool("c", "Bash", {"command": "pytest", "description": "Run the tests"})]
        doing = i.activity(self.record(entries))
        self.assertEqual((doing.state, doing.now), ("working", "Run the tests"))
        self.assertEqual([words for _, words, _ in doing.recent], ["Edited welcome.py", "Read scene.py"])
        self.assertEqual(doing.recent[0][0], "edit")
        done = entries + [self.result("c"), {"type": "assistant", "message": {"role": "assistant",
                                             "stop_reason": "end_turn", "content": [{"type": "text", "text": "Ok"}]}}]
        waiting = i.activity(self.record(done))
        self.assertEqual((waiting.state, waiting.now), ("waiting", None))
        self.assertEqual(waiting.recent[0][1], "Run the tests")
        thinking = i.activity(self.record(entries + [self.result("c")]))
        self.assertEqual(thinking.state, "thinking")
        self.assertIsNone(i.activity(None))

    def test_a_note_of_the_apps_own_with_no_turn_after_it_is_not_thinking(self):
        done = [{"type": "user", "message": {"role": "user", "content": "go"}},
                {"type": "assistant", "message": {"role": "assistant", "stop_reason": "end_turn",
                                                  "content": [{"type": "text", "text": "Done"}]}}]
        note = {"type": "user", "message": {"role": "user", "content":
                "<task-notification>\n<task-id>b6</task-id>\n<status>stopped</status>\n</task-notification>"}}
        self.assertEqual(i.activity(self.record(done + [note])).state, "waiting")
        spoken = {"type": "user", "message": {"role": "user", "content": "<system-reminder>x</system-reminder>\nGo on"}}
        self.assertEqual(i.activity(self.record(done + [note, spoken])).state, "thinking")

    def test_a_turn_the_person_stopped_waits_for_them(self):
        asked = {"type": "user", "message": {"role": "user", "content": "go"}}
        self.assertEqual(i.activity(self.record([asked])).state, "thinking")
        for note in ("[Request interrupted by user]", "[Request interrupted by user for tool use]"):
            stopped = {"type": "user", "message": {"role": "user", "content": [{"type": "text", "text": note}]}}
            self.assertEqual(i.activity(self.record([asked, self.tool("a", "Read", {}), stopped])).state, "waiting")
        plain = {"type": "user", "message": {"role": "user", "content": "[Request interrupted by user]"}}
        self.assertEqual(i.activity(self.record([asked, plain])).state, "waiting")

    def test_a_record_whose_end_holds_no_whole_message_says_nothing(self):
        self.assertIsNone(i.activity(self.record([])))
        picture = {"type": "user", "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "p", "content": "x" * 5000}]}}
        self.assertIsNone(i.activity(self.record([{"type": "user", "message": {"content": "go"}}, picture]), tail=2000))

    def test_tools_in_words(self):
        self.assertEqual(i.describe("Grep", {"pattern": "bar_rect"})[1], "Searched for “bar_rect”")
        self.assertEqual(i.describe("WebFetch", {"url": "https://open-meteo.com/en"})[2], "Reading open-meteo.com")
        self.assertEqual(i.describe("mcp__proxmox-controller__list_guests", {})[1], "Used list guests")
        self.assertEqual(i.describe("Write", {"file_path": "/a/b/c.md"}), ("edit", "Wrote c.md", "Writing c.md"))


class Settings(unittest.TestCase):
    def test_corners_until_chosen_the_market_off_and_a_symbol_checked(self):
        self.assertEqual(i.chosen_layout({}), "corners")
        self.assertEqual(i.chosen_layout({"instruments": "strip"}), "strip")
        self.assertEqual(i.shown({}), {"computer", "clock", "claude", "music", "routines"})
        self.assertEqual(i.shown({"show": {"market": True, "music": False, "routines": False}}),
                         {"computer", "clock", "claude", "market"})
        self.assertEqual(i.chosen_symbol({"symbol": " ethusdt "}), "ETHUSDT")
        self.assertEqual(i.chosen_symbol({"symbol": "BTC/USDT; rm"}), "BTCUSDT")
        self.assertEqual(i.chosen_city({"city": "  Porto "}), "Porto")

    def test_the_stage_has_them_unless_switched_off(self):
        state = scene.SceneState()
        stage = scene.make_scene(lambda: None, state, {"instruments": "strip", "shelves_on": False}, "plain")
        self.addCleanup(stage.shut)
        self.assertEqual(stage.instruments.layout, "strip")
        self.assertEqual(stage.gatherer.wanted, {"computer", "clock", "claude", "music", "routines"})
        bare = scene.make_scene(lambda: None, state, {"instruments": "off", "shelves_on": False}, "plain")
        self.addCleanup(bare.shut)
        self.assertIsNone(bare.gatherer)  # nothing gathered
        self.assertEqual(bare.instruments.names(), [])  # nothing on the stage


class Gathering(unittest.TestCase):
    def test_each_instrument_switched_on_is_gathered_and_it_all_stops(self):
        class Watch:
            cards = i.CardWatch(spawn=lambda command: None)

            def look(self):
                return i.Computer(cpu=0.25)

        def fetch(url):
            if "ticker" in url:
                return {"lastPrice": "100", "priceChangePercent": "1.5"}
            return [[0, 0, 0, 0, "100"]] * 24

        gatherer = i.Gatherer({"show": {"market": True, "clock": False, "music": False}}, fetch=fetch,
                              computer=Watch(), routines=lambda: ROUTINES)
        gatherer.start()
        deadline = time.monotonic() + 3
        while (gatherer.readings().market is None or gatherer.readings().computer.cpu is None) \
                and time.monotonic() < deadline:
            time.sleep(0.02)
        gatherer.stop()
        readings = gatherer.readings()
        self.assertEqual(readings.computer.cpu, 0.25)
        self.assertEqual(readings.market.change, 1.5)
        self.assertIsNone(readings.weather)  # the clock is off: no weather asked
        self.assertIsNone(readings.activity)  # no chat on air
        self.assertEqual(readings.routines, ROUTINES)


class Drawing(unittest.TestCase):
    def full(self):
        return i.Readings(
            computer=i.Computer(0.23, 55.4, 16, [i.Card("GTX 1660 SUPER", 0.0, 30.0), i.Card("RTX 3060", None, None)],
                                (11 * 2**30, 30 * 2**30), (359 * 2**30, 937 * 2**30), 42000.0, 2300.0,
                                [1.0, 5000.0, 42000.0], [10.0, 2300.0, 900.0], 20000.0),
            weather=i.Weather("Porto", 17.8, 95, 8.1, [("Tue", 20.6, 61), ("Wed", 19.1, 73), ("Thu", 17.5, 0)]),
            market=i.Market("BTCUSDT", 76902.0, -1.1, [77000.0, 76500.0, 76902.0]),
            music=i.Music("Mix 07", "Trance AutoDJ", 161.0, 425.0, True),
            activity=i.Activity("working", "Run the tests", [("edit", "Edited welcome.py", time.time() - 90)]),
            routines=ROUTINES)

    def test_every_layout_draws_at_any_size_with_or_without_readings(self):
        claude = Claude("Συνέχεια MD2", "/home/u/Claude/Voice", time.time() - 2520, "S22 Ultra", True)
        everything = {"computer", "clock", "claude", "music", "market", "routines"}
        for layout in ("corners", "strip"):
            for wanted in (everything, {"claude"}, {"music"}, {"market", "clock"}, {"routines"}):
                for readings in (i.Readings(), self.full()):
                    for width, height in ((3840, 2160), (1920, 1080), (1280, 720)):
                        view = InstrumentsView(layout, wanted, city=True)
                        image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
                        painter = QPainter(image)
                        view.draw(painter, width, height, readings, claude if readings.activity else Claude())
                        painter.end()
                        for name, rect, _ in view.layout_places(width, height):
                            self.assertGreaterEqual(rect.left(), 0)
                            self.assertLessEqual(rect.right(), width + 0.5, (layout, name))
                            self.assertLessEqual(rect.bottom(), height + 0.5, (layout, name))

    def test_the_clock_asks_no_date_format_windows_refuses(self):
        real = time.strftime

        def windows(form, moment=None):  # Windows' strftime refuses Linux's own "%-d" and its kind
            if "%-" in form:
                raise ValueError("Invalid format string")
            return real(form, moment) if moment is not None else real(form)

        view = InstrumentsView("corners", {"clock"}, city=False)
        image = QImage(1920, 1080, QImage.Format.Format_ARGB32_Premultiplied)
        painter = QPainter(image)
        with unittest.mock.patch("time.strftime", windows):
            view.draw(painter, 1920, 1080, i.Readings(), Claude())
        painter.end()

    def test_drawn_again_only_when_what_it_shows_changes(self):
        now = [1000.0]
        view = InstrumentsView("corners", {"computer", "claude"}, city=False, clock=lambda: now[0])
        readings, claude = self.full(), Claude()
        image = QImage(1920, 1080, QImage.Format.Format_ARGB32_Premultiplied)
        painter = QPainter(image)
        view.draw(painter, 1920, 1080, readings, claude)
        first = {name: picture.cacheKey() for name, (_, picture, _) in view._cache.items()}
        view.draw(painter, 1920, 1080, readings, claude)
        self.assertEqual({name: picture.cacheKey() for name, (_, picture, _) in view._cache.items()}, first)
        now[0] += 1
        view.draw(painter, 1920, 1080, readings, claude)
        self.assertNotEqual({name: picture.cacheKey() for name, (_, picture, _) in view._cache.items()}, first)
        painter.end()
        self.assertEqual([name for name, _, _ in view.layout_places(1920, 1080)], ["computer", "claude"])

    def test_a_budget_draws_one_panel_a_frame_the_missing_first(self):
        now = [1000.0]
        view = InstrumentsView("corners", {"computer", "clock", "claude"}, city=False, clock=lambda: now[0])
        claude = Claude()
        image = QImage(1920, 1080, QImage.Format.Format_ARGB32_Premultiplied)
        painter = QPainter(image)
        view.draw(None, 1920, 1080, self.full(), claude, budget=1)  # made ready, nothing laid down
        self.assertEqual(len(view._cache), 1)
        view.draw(painter, 1920, 1080, self.full(), claude, budget=1)
        view.draw(painter, 1920, 1080, self.full(), claude, budget=1)
        self.assertEqual(set(view._cache), {"computer", "clock", "claude"})
        first = {name: picture.cacheKey() for name, (_, picture, _) in view._cache.items()}
        now[0] += 1  # a second on: all three show something new, one is drawn again each time
        view.draw(painter, 1920, 1080, self.full(), claude, budget=1)
        again = {name: picture.cacheKey() for name, (_, picture, _) in view._cache.items()}
        self.assertEqual(sum(again[n] != first[n] for n in first), 1)
        view.draw(painter, 1920, 1080, self.full(), claude, budget=2)
        view.draw(painter, 1920, 1080, self.full(), claude, budget=1)
        painter.end()

    def test_numbers_in_words(self):
        self.assertEqual((rate(None), rate(512), rate(41100), rate(2_400_000)), ("—", "512 B/s", "41.1 KB/s",
                                                                                   "2.4 MB/s"))
        self.assertEqual((price(76902.4), price(3.14159), price(0.000123)), ("$76,902", "$3.14", "$0.00012"))
        items = strip_items(self.full(), {"computer", "market", "clock", "music", "routines"}, True, time.time())
        self.assertEqual([name for name, _ in items], ["CPU", "GTX 1660 SUPER", "RTX 3060", "MEMORY", "NETWORK",
                                                       "BTC", "PORTO", "TIME", "NOW PLAYING", "ROUTINE"])
        self.assertTrue(items[-1][1].startswith("Morning report  running"))

    def test_the_routines_panel_stands_only_with_routines_and_where_nothing_else_does(self):
        everything = {"computer", "clock", "claude", "music", "market", "routines"}
        view = InstrumentsView("corners", everything, city=True,
                               shelves={"right": [ShelfApp(str(n), "App", QImage()) for n in range(5)]})
        self.assertNotIn("routines", view.names())  # none read yet
        image = QImage(2560, 1440, QImage.Format.Format_ARGB32_Premultiplied)
        painter = QPainter(image)
        view.draw(painter, 2560, 1440, self.full(), Claude())
        places = {name: rect for name, rect, _ in view.layout_places(2560, 1440)}
        self.assertIn("routines", places)
        others = [rect for name, rect in places.items() if name != "routines"]
        self.assertFalse(any(places["routines"].intersects(rect) for rect in others))
        # nothing in the way: under the clock, at its right edge
        view = InstrumentsView("corners", everything, city=True)
        view.draw(painter, 2560, 1440, self.full(), Claude())
        places = {name: rect for name, rect, _ in view.layout_places(2560, 1440)}
        self.assertAlmostEqual(places["routines"].right(), places["clock"].right())
        self.assertGreater(places["routines"].top(), places["clock"].bottom())
        # where the person left it, it stays; no routines any more, no panel
        view.kept["routines"] = (0.4, 0.5, 1.0)
        self.assertAlmostEqual(dict((n, r) for n, r, _ in view.layout_places(2560, 1440))["routines"].x(), 1024)
        view.draw(painter, 2560, 1440, i.Readings(routines=[]), Claude())
        painter.end()
        self.assertNotIn("routines", view.names())
        self.assertIn("routines", chosen_places({"places": {"routines": [0.4, 0.5, 1.0]}}))


if __name__ == "__main__":
    unittest.main()
