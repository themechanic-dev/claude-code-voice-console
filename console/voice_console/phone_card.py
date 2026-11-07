"""The Phone card: the switch that lets paired phones connect (off: no phone can, the port is closed), pairing a new
phone with a QR code (in a small window of its own, opened by the person), and the paired phones, each with a way to
remove it. The switch is remembered: on, the console listens again when it starts."""

from __future__ import annotations

import ipaddress
import time

from PySide6.QtCore import Qt
from PySide6.QtNetwork import QAbstractSocket, QNetworkInterface
from PySide6.QtWidgets import (QButtonGroup, QDialog, QFrame, QHBoxLayout, QLabel, QMessageBox, QPushButton,
                               QVBoxLayout, QWidget)

from voice_console import theme
from voice_console.phone import LinkStatus, Phone, PhoneLink
from voice_console.qr import QrCode
from voice_console.widgets import dot, when

VIRTUAL = ("docker", "br-", "veth", "virbr", "vmnet", "vboxnet", "lxc", "lxd", "podman", "cni", "flannel")
TAILSCALE = ipaddress.ip_network("100.64.0.0/10")
OFF_TEXT = "Off: no phone can connect. Switch on to let your paired phones connect over this Wi-Fi."
PAIRING_TEXT = ("Open the Voice Console app on your phone and scan this code. The phone must be on the same Wi-Fi as "
                "this computer.")


def lan_addresses() -> list[str]:
    """This computer's IPv4 addresses a phone could reach: the home network's first, then Tailscale's (100.64/10),
    then any other; never loopback, link-local or a container's bridge."""
    flags = QNetworkInterface.InterfaceFlag
    found = []
    for interface in QNetworkInterface.allInterfaces():
        state = interface.flags()
        if not (state & flags.IsUp and state & flags.IsRunning) or state & flags.IsLoopBack:
            continue
        if interface.name().startswith(VIRTUAL):
            continue
        for entry in interface.addressEntries():
            ip = entry.ip()
            if (ip.protocol() == QAbstractSocket.NetworkLayerProtocol.IPv4Protocol and not ip.isLoopback()
                    and not ip.isLinkLocal() and ip.toString() not in found):
                found.append(ip.toString())

    def rank(text: str) -> int:
        address = ipaddress.ip_address(text)
        if address in TAILSCALE:
            return 1
        return 0 if address.is_private else 2

    return sorted(found, key=rank)


class PhoneRow(QWidget):
    """A paired phone: a dot (green while connected), its name, when it was last connected, and Remove."""

    def __init__(self, phone: Phone, connected: bool, remove):
        super().__init__()
        c = theme.colors()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 2, 0, 2)
        layout.setSpacing(10)
        mark = QLabel()
        mark.setPixmap(dot(c.success if connected else c.border))
        mark.setFixedWidth(12)
        layout.addWidget(mark)
        lines = QVBoxLayout()
        lines.setSpacing(1)
        self.name_label = QLabel(f"<b>{phone.name.replace('&', '&amp;').replace('<', '&lt;')}</b>")
        lines.addWidget(self.name_label)
        if connected:
            detail = "connected now"
        elif phone.last_seen > phone.paired_at:
            detail = f"last connected {when(phone.last_seen)}"
        else:
            detail = f"paired {when(phone.paired_at)}"
        self.detail_label = QLabel(detail)
        self.detail_label.setObjectName("caption")
        lines.addWidget(self.detail_label)
        layout.addLayout(lines, 1)
        self.remove_button = QPushButton("Remove")
        self.remove_button.setProperty("kind", "flat")
        self.remove_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.remove_button.setToolTip("Forget this phone: it cannot connect again until it is paired again.")
        self.remove_button.clicked.connect(lambda: remove(phone))
        layout.addWidget(self.remove_button)


class PairingDialog(QDialog):
    """The QR code for pairing, large enough for a phone's camera, with how long it still works. Closing it ends the
    code."""

    def __init__(self, parent: QWidget, cancel):
        super().__init__(parent)
        self.setWindowTitle("Pair a phone")
        self.setModal(False)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 18)
        layout.setSpacing(12)
        self.qr = QrCode(264)
        layout.addWidget(self.qr, 0, Qt.AlignmentFlag.AlignHCenter)
        self.text = QLabel(PAIRING_TEXT)
        self.text.setWordWrap(True)
        self.text.setFixedWidth(self.qr.width())
        self.text.setMinimumHeight(self.text.heightForWidth(self.qr.width()))  # a window does not do it by itself
        layout.addWidget(self.text, 0, Qt.AlignmentFlag.AlignHCenter)
        self.countdown = QLabel()
        self.countdown.setObjectName("caption")
        layout.addWidget(self.countdown)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cancel_button.clicked.connect(self.reject)
        buttons.addWidget(self.cancel_button)
        layout.addLayout(buttons)
        self.setFixedWidth(self.qr.width() + 44)
        self.rejected.connect(cancel)  # Cancel, Escape or the window's close button


class PhoneCard(QFrame):
    def __init__(self, link: PhoneLink, addresses=lan_addresses):
        """`addresses`: gives this computer's addresses for the QR code and the card (tests give their own)."""
        super().__init__()
        self.link = link
        self.addresses = addresses
        self.setObjectName("card")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(8)
        self._layout = layout

        top = QHBoxLayout()
        top.setSpacing(8)
        self.pill = QLabel()
        self.pill.setProperty("pill", True)
        top.addWidget(self.pill)
        top.addStretch(1)
        self.pair_button = QPushButton("Pair a phone")
        self.pair_button.setCursor(Qt.CursorShape.PointingHandCursor)
        top.addWidget(self.pair_button)
        switch = QHBoxLayout()
        switch.setSpacing(4)
        self.group = QButtonGroup(self)
        self.off_button, self.on_button = QPushButton("Off"), QPushButton("On")
        for button in (self.off_button, self.on_button):
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setMinimumWidth(56)
            self.group.addButton(button)
            switch.addWidget(button)
        self.off_button.setToolTip("No phone can connect: the console does not listen at all.")
        self.on_button.setToolTip("Paired phones can connect over this Wi-Fi. Stays on when the console restarts.")
        top.addLayout(switch)
        layout.addLayout(top)

        self.detail = QLabel()
        self.detail.setObjectName("dim")
        self.detail.setWordWrap(True)
        self.detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.detail)
        self.away = QLabel()
        self.away.setObjectName("caption")
        self.away.setWordWrap(True)
        self.away.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.away)


        self.pairing = PairingDialog(self, self.cancel)
        self.qr, self.countdown, self.cancel_button = self.pairing.qr, self.pairing.countdown, self.pairing.cancel_button

        self.message = QLabel()
        self.message.setWordWrap(True)
        self.message.hide()
        layout.addWidget(self.message)

        self.rows_box = QVBoxLayout()
        self.rows_box.setSpacing(2)
        layout.addLayout(self.rows_box)
        self.no_phone = QLabel("No phone paired yet.")
        self.no_phone.setObjectName("caption")
        layout.addWidget(self.no_phone)

        self.on_button.clicked.connect(self.switch_on)
        self.off_button.clicked.connect(self.switch_off)
        self.pair_button.clicked.connect(self.pair)
        self._shown: tuple | None = None
        self._rows_shown: tuple | None = None
        self._pairing_shown = False
        if link.enabled:  # left on: listen again
            link.start()
        self.update_view()

    def set_compact(self, on: bool) -> None:
        """Closer together in a short console window."""
        self._layout.setContentsMargins(*((12, 8, 12, 8) if on else (16, 14, 16, 14)))
        self._layout.setSpacing(4 if on else 8)

    # What the person does

    def switch_on(self) -> None:
        self.link.start()
        self.update_view()

    def switch_off(self) -> None:
        self.cancel()
        self.link.stop()
        self.update_view()

    def pair(self) -> None:
        addresses = self.addresses()
        if not addresses:
            self._say("This computer has no network address a phone could reach.", problem=True)
            return
        self.qr.set_text(self.link.start_pairing(addresses))
        self._pairing_shown = True
        self.message.hide()
        self.update_view()
        self.pairing.adjustSize()
        self.pairing.show()
        self.pairing.raise_()
        self.pairing.activateWindow()

    def cancel(self) -> None:
        self.link.cancel_pairing()
        self._pairing_shown = False
        self.pairing.hide()  # not reject(): that would come back here
        self.qr.set_text("")

    def remove(self, phone: Phone) -> None:
        if self.confirm_remove(phone.name):
            self.link.remove(phone.device_id)
            self._say(f"{phone.name} is removed. It can connect again only after it is paired again.")
            self.update_view()

    def confirm_remove(self, name: str) -> bool:
        answer = QMessageBox.question(
            self, "Remove phone", f"Remove {name}? It will not be able to connect until you pair it again.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        return answer == QMessageBox.StandardButton.Yes

    def shutdown(self) -> None:
        """The console is closing: stop listening, but keep the switch as it is for the next start."""
        self.link.shutdown()

    # What the card shows; called every second by the window

    def update_view(self) -> None:
        status = self.link.status()
        self._show_state(status)
        if self._pairing_shown:
            if status.pairing_left > 0:
                minutes, seconds = divmod(status.pairing_left, 60)
                self.countdown.setText(f"The code works for {minutes}:{seconds:02d} more, and only once.")
            else:
                self.cancel()
                self._say(f"{status.paired} is paired." if status.paired else
                          "The code ran out. Press Pair a phone for a new one.")
        self._show_rows(status)

    def _show_state(self, status: LinkStatus) -> None:
        enabled = self.link.enabled
        addresses = self.addresses()
        self.link.set_addresses(addresses)  # the phones learn a new address (Tailscale's…) without pairing again
        address = (addresses or ["this computer"])[0] if status.listening and not status.connected else ""
        tailscale = next((a for a in addresses if ipaddress.ip_address(a) in TAILSCALE), None)
        shown = (enabled, status.listening, status.port, status.error, status.connected, address, tailscale,
                 theme.is_dark())
        if shown == self._shown:
            return
        self._shown = shown
        (self.on_button if enabled else self.off_button).setChecked(True)
        if status.error:
            pill, state, text = "Error", "error", status.error
        elif not status.listening:
            pill, state, text = "Off", "offline", OFF_TEXT
        elif status.connected:
            pill, state, text = "Connected", "online", f"{', '.join(status.connected)} connected."
        else:
            pill, state = "Waiting", "unknown"
            text = f"Waiting for your phone at {address}, port {status.port}. It must be on the same Wi-Fi."
        self.away.setText(f"Away from home: through Tailscale, at {tailscale}." if tailscale else
                          "Away from home: not set up (Help → Away from home).")
        self.pill.setText(pill)
        self.pill.setProperty("state", state)
        theme.refresh_widget_style(self.pill)
        self.detail.setText(text)
        self.detail.setObjectName("problem" if status.error else "dim")
        theme.refresh_widget_style(self.detail)
        self.pair_button.setEnabled(status.listening)
        if not status.listening and self._pairing_shown:
            self.cancel()

    def _show_rows(self, status: LinkStatus) -> None:
        phones = self.link.phones()
        shown = (tuple(phones), status.connected_ids, theme.is_dark(), time.strftime("%Y%m%d"))
        if shown == self._rows_shown:
            return
        self._rows_shown = shown
        while self.rows_box.count():
            widget = self.rows_box.takeAt(0).widget()
            if widget is not None:
                widget.deleteLater()
        for phone in phones:
            self.rows_box.addWidget(PhoneRow(phone, phone.device_id in status.connected_ids, self.remove))
        self.no_phone.setVisible(not phones)

    def rows(self) -> list[PhoneRow]:
        return [self.rows_box.itemAt(i).widget() for i in range(self.rows_box.count())]

    def _say(self, text: str, problem: bool = False) -> None:
        self.message.setText(text)
        self.message.setObjectName("problem" if problem else "")
        theme.refresh_widget_style(self.message)
        self.message.show()
