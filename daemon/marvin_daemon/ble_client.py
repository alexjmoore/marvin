"""Async BLE client for Marvin CoreS3 (bleak / BlueZ) with mockable transport interface."""

from __future__ import annotations

import abc
import asyncio
import json
import logging
import shutil
import uuid
from typing import Any, Awaitable, Callable

from .adpcm import (
    DEFAULT_ADPCM_PAYLOAD_BYTES,
    DEFAULT_SAMPLES_PER_PACKET,
    PACKET_HEADER_SIZE,
    encode_pcm_stream,
)
from .config import DaemonConfig
from .protocol import (
    AUDIO_DOWN_UUID,
    AUDIO_UP_UUID,
    CTRL_RX_UUID,
    CTRL_TX_UUID,
    SERVICE_UUID,
    STATUS_UUID,
    AudioEndMessage,
    AudioStartMessage,
    ControlFrameReassembler,
    CtrlRxMessage,
    CtrlTxMessage,
    frame_control_message,
    parse_ctrl_tx,
    serialize_ctrl_msg,
)

logger = logging.getLogger(__name__)

NotifyCallback = Callable[[bytes], Awaitable[None] | None]
CtrlTxHandler = Callable[[CtrlTxMessage], Awaitable[None]]
AudioUpHandler = Callable[[bytes], Awaitable[None]]
StatusHandler = Callable[[dict[str, Any]], Awaitable[None]]
ConnectionHandler = Callable[[bool, int], Awaitable[None]]


class BleTransport(abc.ABC):
    """Abstract transport layer so BLE logic can run over real bleak or an in-memory mock."""

    @property
    @abc.abstractmethod
    def is_connected(self) -> bool:
        ...

    @property
    @abc.abstractmethod
    def mtu(self) -> int:
        ...

    @abc.abstractmethod
    async def connect(
        self,
        *,
        on_disconnect: Callable[[], None],
        on_ctrl_tx_raw: NotifyCallback,
        on_audio_up_raw: NotifyCallback,
        on_status_raw: NotifyCallback,
    ) -> None:
        ...

    @abc.abstractmethod
    async def disconnect(self) -> None:
        ...

    @abc.abstractmethod
    async def write_ctrl(self, chunk: bytes) -> None:
        ...

    @abc.abstractmethod
    async def write_audio_down(self, packet: bytes) -> None:
        ...

    @abc.abstractmethod
    async def read_status(self) -> bytes | None:
        ...


class BleakTransport(BleTransport):
    """Production BLE transport powered by bleak (BlueZ on Linux / Intel AX211)."""

    def __init__(
        self,
        *,
        device_name: str = "Marvin-CoreS3",
        device_address: str | None = None,
        scan_timeout_s: float = 8.0,
    ) -> None:
        self._device_name = device_name
        self._device_address = device_address
        self._scan_timeout_s = scan_timeout_s
        self._client: Any = None
        self._mtu: int = 247
        self._last_known_address: str | None = device_address

    @staticmethod
    def _parse_connected_bluetoothctl_devices(
        output: str, *, device_name: str, device_address: str | None = None
    ) -> list[str]:
        """Parse `bluetoothctl devices Connected` lines and return matching MAC addresses."""
        matches: list[str] = []
        want_addr = device_address.upper() if device_address else None
        for raw_line in output.splitlines():
            line = raw_line.strip()
            if not line.startswith("Device "):
                continue
            parts = line.split(None, 2)
            if len(parts) < 2:
                continue
            mac = parts[1].strip().upper()
            name = parts[2].strip() if len(parts) >= 3 else ""
            if (want_addr and mac == want_addr) or (device_name and name == device_name):
                matches.append(mac)
        return matches

    async def _clear_stale_bluez_connection(self) -> bool:
        """Disconnect a stale BlueZ connection to Marvin so the device resumes BLE advertising."""
        btctl = shutil.which("bluetoothctl")
        if not btctl:
            return False
        try:
            proc = await asyncio.create_subprocess_exec(
                btctl,
                "devices",
                "Connected",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            stdout_bytes, _ = await asyncio.wait_for(proc.communicate(), timeout=3.0)
        except Exception as exc:
            logger.debug("bluetoothctl query failed: %s", exc)
            return False

        macs = self._parse_connected_bluetoothctl_devices(
            stdout_bytes.decode("utf-8", errors="replace"),
            device_name=self._device_name,
            device_address=self._device_address or self._last_known_address,
        )
        if not macs:
            return False

        cleared = False
        for mac in macs:
            logger.info("Clearing stale BlueZ connection to %s (%s) so it resumes advertising", self._device_name, mac)
            try:
                disc = await asyncio.create_subprocess_exec(
                    btctl,
                    "disconnect",
                    mac,
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                await asyncio.wait_for(disc.communicate(), timeout=3.0)
                cleared = True
            except Exception as exc:
                logger.debug("bluetoothctl disconnect %s failed: %s", mac, exc)
        if cleared:
            await asyncio.sleep(0.6)
        return cleared

    async def _scan_for_device(self, scanner_cls: Any, timeout_s: float) -> Any:
        if self._device_address:
            return await scanner_cls.find_device_by_address(
                self._device_address, timeout=timeout_s
            )

        def _matches(device: Any, adv_data: Any) -> bool:
            name = (device.name or getattr(adv_data, "local_name", None) or "").strip()
            if name == self._device_name:
                return True
            uuids = [u.lower() for u in (getattr(adv_data, "service_uuids", None) or [])]
            return SERVICE_UUID.lower() in uuids

        return await scanner_cls.find_device_by_filter(_matches, timeout=timeout_s)

    @property
    def is_connected(self) -> bool:
        return bool(self._client is not None and self._client.is_connected)

    @property
    def mtu(self) -> int:
        return self._mtu

    async def connect(
        self,
        *,
        on_disconnect: Callable[[], None],
        on_ctrl_tx_raw: NotifyCallback,
        on_audio_up_raw: NotifyCallback,
        on_status_raw: NotifyCallback,
    ) -> None:
        try:
            from bleak import BleakClient, BleakScanner
        except ImportError as exc:
            raise RuntimeError(
                "bleak is not installed. Run scripts/setup_daemon.sh or pass --mock-ble."
            ) from exc

        target = await self._scan_for_device(BleakScanner, self._scan_timeout_s)
        if target is None:
            # If a prior daemon process died without cleanly closing BlueZ, the ESP32 stays
            # connected to BlueZ and won't advertise; disconnect the stale link and re-scan.
            if await self._clear_stale_bluez_connection():
                target = await self._scan_for_device(
                    BleakScanner, min(self._scan_timeout_s, 5.0)
                )

        if target is None:
            raise TimeoutError(
                f"BLE device {self._device_address or self._device_name!r} not found during scan"
            )
        target_addr = getattr(target, "address", None)
        if isinstance(target_addr, str) and target_addr:
            self._last_known_address = target_addr

        loop = asyncio.get_running_loop()

        def _disconnected_cb(_client: Any) -> None:
            loop.call_soon_threadsafe(on_disconnect)

        client = BleakClient(target, disconnected_callback=_disconnected_cb)
        await client.connect()
        self._client = client

        # On Linux/BlueZ, bleak requires _acquire_mtu() after connect() before reading mtu_size.
        backend = getattr(client, "_backend", None)
        if backend is not None and hasattr(backend, "_acquire_mtu"):
            try:
                await backend._acquire_mtu()
            except Exception as exc:
                logger.debug("BlueZ _acquire_mtu() failed: %s", exc)

        # Read negotiated ATT MTU (falls back to 247 if unavailable)
        mtu_size = getattr(client, "mtu_size", None)
        if isinstance(mtu_size, int) and mtu_size >= 23:
            self._mtu = mtu_size
        else:
            self._mtu = 247

        def _wrap_notify(cb: NotifyCallback) -> Callable[[Any, bytearray], None]:
            def _handler(_sender: Any, data: bytearray) -> None:
                res = cb(bytes(data))
                if asyncio.iscoroutine(res):
                    loop.create_task(res)

            return _handler

        await client.start_notify(CTRL_TX_UUID, _wrap_notify(on_ctrl_tx_raw))
        await client.start_notify(AUDIO_UP_UUID, _wrap_notify(on_audio_up_raw))
        try:
            await client.start_notify(STATUS_UUID, _wrap_notify(on_status_raw))
        except Exception as exc:
            logger.debug("STATUS notify optional or unsupported: %s", exc)

    async def disconnect(self) -> None:
        client = self._client
        self._client = None
        if client is not None:
            try:
                if client.is_connected:
                    await client.disconnect()
            except Exception as exc:
                logger.debug("Error during bleak disconnect: %s", exc)

    async def write_ctrl(self, chunk: bytes) -> None:
        if not self.is_connected:
            raise ConnectionError("BLE device not connected")
        await self._client.write_gatt_char(CTRL_RX_UUID, chunk, response=True)

    async def write_audio_down(self, packet: bytes) -> None:
        if not self.is_connected:
            raise ConnectionError("BLE device not connected")
        await self._client.write_gatt_char(AUDIO_DOWN_UUID, packet, response=False)

    async def read_status(self) -> bytes | None:
        if not self.is_connected:
            return None
        try:
            data = await self._client.read_gatt_char(STATUS_UUID)
            return bytes(data)
        except Exception as exc:
            logger.debug("Failed to read STATUS characteristic: %s", exc)
            return None


class MockBleTransport(BleTransport):
    """In-memory mock BLE transport for `--mock-ble` mode and automated tests."""

    def __init__(self, *, mtu: int = 247, initial_status: dict[str, Any] | None = None) -> None:
        self._connected = False
        self._mtu = mtu
        self._initial_status = initial_status or {
            "battery_pct": 92,
            "charging": False,
            "screen_on": True,
            "theme": "cyber_bot",
            "muted": False,
        }
        self._on_disconnect: Callable[[], None] | None = None
        self._on_ctrl_tx_raw: NotifyCallback | None = None
        self._on_audio_up_raw: NotifyCallback | None = None
        self._on_status_raw: NotifyCallback | None = None

        self._rx_reassembler = ControlFrameReassembler()
        self.raw_ctrl_writes: list[bytes] = []
        self.sent_ctrl_messages: list[dict[str, Any]] = []
        self.sent_audio_packets: list[bytes] = []

    @property
    def is_connected(self) -> bool:
        return self._connected

    @property
    def mtu(self) -> int:
        return self._mtu

    async def connect(
        self,
        *,
        on_disconnect: Callable[[], None],
        on_ctrl_tx_raw: NotifyCallback,
        on_audio_up_raw: NotifyCallback,
        on_status_raw: NotifyCallback,
    ) -> None:
        self._on_disconnect = on_disconnect
        self._on_ctrl_tx_raw = on_ctrl_tx_raw
        self._on_audio_up_raw = on_audio_up_raw
        self._on_status_raw = on_status_raw
        self._connected = True

    async def disconnect(self) -> None:
        was_connected = self._connected
        self._connected = False
        if was_connected and self._on_disconnect is not None:
            self._on_disconnect()

    async def write_ctrl(self, chunk: bytes) -> None:
        if not self._connected:
            raise ConnectionError("Mock BLE not connected")
        self.raw_ctrl_writes.append(bytes(chunk))
        msg = self._rx_reassembler.feed_json(chunk)
        if msg is not None:
            self.sent_ctrl_messages.append(msg)

    async def write_audio_down(self, packet: bytes) -> None:
        if not self._connected:
            raise ConnectionError("Mock BLE not connected")
        self.sent_audio_packets.append(bytes(packet))

    async def read_status(self) -> bytes | None:
        if not self._connected:
            return None
        return json.dumps(self._initial_status).encode("utf-8")

    # ------------------------------------------------------------------
    # Simulation helpers (for tests & interactive dev without hardware)
    # ------------------------------------------------------------------

    async def simulate_ctrl_tx(
        self,
        payload: dict[str, Any],
        *,
        max_packet_size: int | None = None,
    ) -> None:
        if self._on_ctrl_tx_raw is None:
            return
        pkt_size = max_packet_size or max(20, self._mtu - 3)
        for chunk in frame_control_message(payload, max_packet_size=pkt_size):
            res = self._on_ctrl_tx_raw(chunk)
            if asyncio.iscoroutine(res):
                await res

    async def simulate_audio_up_packet(self, packet: bytes) -> None:
        if self._on_audio_up_raw is None:
            return
        res = self._on_audio_up_raw(packet)
        if asyncio.iscoroutine(res):
            await res

    async def simulate_audio_up_pcm(
        self,
        pcm_bytes: bytes,
        *,
        samples_per_packet: int = DEFAULT_SAMPLES_PER_PACKET,
    ) -> None:
        for packet in encode_pcm_stream(pcm_bytes, samples_per_packet=samples_per_packet):
            await self.simulate_audio_up_packet(packet)

    async def simulate_status(self, payload: dict[str, Any]) -> None:
        if self._on_status_raw is None:
            return
        res = self._on_status_raw(json.dumps(payload).encode("utf-8"))
        if asyncio.iscoroutine(res):
            await res


class MarvinBleClient:
    """High-level async BLE client managing reconnect loop, framed CTRL, and paced AUDIO_DOWN."""

    def __init__(
        self,
        config: DaemonConfig,
        *,
        transport: BleTransport | None = None,
        on_ctrl_tx: CtrlTxHandler | None = None,
        on_audio_up: AudioUpHandler | None = None,
        on_status: StatusHandler | None = None,
        on_connection_change: ConnectionHandler | None = None,
    ) -> None:
        self._config = config
        if transport is not None:
            self.transport = transport
        elif config.mock_ble:
            self.transport = MockBleTransport()
        else:
            self.transport = BleakTransport(
                device_name=config.ble_device_name,
                device_address=config.ble_device_address,
                scan_timeout_s=config.ble_scan_timeout_s,
            )

        self._on_ctrl_tx = on_ctrl_tx
        self._on_audio_up = on_audio_up
        self._on_status = on_status
        self._on_connection_change = on_connection_change

        self._reassembler = ControlFrameReassembler()
        self._ctrl_lock = asyncio.Lock()
        self._running = False
        self._reconnect_task: asyncio.Task[None] | None = None
        self._disconnected_event = asyncio.Event()
        self._audio_stream_task: asyncio.Task[None] | None = None

    @property
    def is_connected(self) -> bool:
        return self.transport.is_connected

    @property
    def mtu(self) -> int:
        return self.transport.mtu

    @property
    def max_ctrl_packet_size(self) -> int:
        return max(20, self.transport.mtu - 3)

    @property
    def max_audio_payload_bytes(self) -> int:
        return min(
            DEFAULT_ADPCM_PAYLOAD_BYTES,
            max(14, self.max_ctrl_packet_size - PACKET_HEADER_SIZE),
        )

    async def start(self) -> None:
        """Start the BLE client and auto-reconnect background loop."""
        if self._running:
            return
        self._running = True
        if isinstance(self.transport, MockBleTransport):
            await self._connect_once()
        else:
            self._reconnect_task = asyncio.create_task(
                self._reconnect_loop(), name="marvin-ble-reconnect"
            )

    async def stop(self) -> None:
        """Stop reconnect loop, cancel any audio stream, and disconnect cleanly."""
        self._running = False
        await self.cancel_audio_stream()
        if self._reconnect_task is not None:
            self._reconnect_task.cancel()
            try:
                await self._reconnect_task
            except asyncio.CancelledError:
                pass
            self._reconnect_task = None
        await self.transport.disconnect()

    async def _connect_once(self) -> None:
        self._disconnected_event.clear()
        self._reassembler.reset()
        await self.transport.connect(
            on_disconnect=self._handle_disconnect,
            on_ctrl_tx_raw=self._handle_ctrl_tx_raw,
            on_audio_up_raw=self._handle_audio_up_raw,
            on_status_raw=self._handle_status_raw,
        )
        logger.info("Connected to %s (MTU=%d)", self._config.ble_device_name, self.mtu)
        if self._on_connection_change is not None:
            await self._on_connection_change(True, self.mtu)

        initial_status = await self.transport.read_status()
        if initial_status:
            await self._handle_status_raw(initial_status)

    async def _reconnect_loop(self) -> None:
        backoff = self._config.ble_reconnect_delay_s
        while self._running:
            try:
                await self._connect_once()
                backoff = self._config.ble_reconnect_delay_s
                await self._disconnected_event.wait()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.info(
                    "BLE scan/connect retry in %.1fs (%s)",
                    backoff,
                    exc,
                )
            if not self._running:
                break
            await asyncio.sleep(backoff)
            backoff = min(backoff * 1.5, self._config.ble_max_reconnect_delay_s)

    def _handle_disconnect(self) -> None:
        logger.info("BLE device disconnected")
        self._reassembler.reset()
        self._disconnected_event.set()
        if self._on_connection_change is not None:
            try:
                loop = asyncio.get_running_loop()
                loop.create_task(self._on_connection_change(False, self.mtu))
            except RuntimeError:
                pass

    async def _handle_ctrl_tx_raw(self, data: bytes) -> None:
        try:
            decoded = self._reassembler.feed_json(data)
        except Exception as exc:
            logger.warning("Failed to decode CTRL_TX frame: %s", exc)
            self._reassembler.reset()
            return
        if decoded is None:
            return
        msg = parse_ctrl_tx(decoded)
        if self._on_ctrl_tx is not None:
            try:
                await self._on_ctrl_tx(msg)
            except Exception:
                logger.exception("Error handling CTRL_TX message %s", msg)

    async def _handle_audio_up_raw(self, data: bytes) -> None:
        if self._on_audio_up is not None:
            try:
                await self._on_audio_up(data)
            except Exception:
                logger.exception("Error handling AUDIO_UP packet")

    async def _handle_status_raw(self, data: bytes) -> None:
        try:
            parsed = json.loads(data.decode("utf-8"))
            if not isinstance(parsed, dict):
                return
        except Exception:
            logger.debug("Ignoring non-JSON STATUS notification (%d bytes)", len(data))
            return
        if self._on_status is not None:
            try:
                await self._on_status(parsed)
            except Exception:
                logger.exception("Error handling STATUS payload")

    # ------------------------------------------------------------------
    # Outbound CTRL_RX and AUDIO_DOWN
    # ------------------------------------------------------------------

    async def send_ctrl(self, msg: CtrlRxMessage | dict[str, Any]) -> bool:
        """Frame and write a control message to CTRL_RX. Returns False if offline."""
        if not self.is_connected:
            logger.debug("Skipping CTRL_RX send while BLE disconnected: %s", msg)
            return False
        payload = serialize_ctrl_msg(msg)
        chunks = frame_control_message(payload, max_packet_size=self.max_ctrl_packet_size)
        async with self._ctrl_lock:
            if not self.is_connected:
                return False
            try:
                for chunk in chunks:
                    await self.transport.write_ctrl(chunk)
            except Exception as exc:
                logger.warning("Failed writing CTRL_RX: %s", exc)
                return False
        return True

    async def cancel_audio_stream(self) -> None:
        """Cancel any active TTS AUDIO_DOWN stream."""
        task = self._audio_stream_task
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        self._audio_stream_task = None

    async def stream_adpcm_packets(
        self,
        packets: list[bytes],
        *,
        stream_id: str | None = None,
        sample_rate: int = 16000,
        samples_per_packet: int | None = None,
        auto_record: bool = False,
        conversation_id: str = "",
    ) -> bool:
        """Stream pre-encoded IMA-ADPCM packets over AUDIO_DOWN with burst + monotonic pacing."""
        if not packets or not self.is_connected:
            return False

        await self.cancel_audio_stream()
        sid = stream_id or f"tts-{uuid.uuid4().hex[:8]}"
        spp = samples_per_packet or (self.max_audio_payload_bytes * 2)

        async def _stream() -> None:
            started = await self.send_ctrl(
                AudioStartMessage(
                    stream_id=sid,
                    sample_rate=sample_rate,
                    auto_record=auto_record,
                    conversation_id=conversation_id,
                )
            )
            if not started:
                return

            packet_duration_s = spp / max(1, int(sample_rate))
            base_pace_s = max(0.0, float(self._config.ble_audio_pace_s))
            if base_pace_s <= 0.0:
                steady_pace_s = 0.0
                burst_pace_s = 0.0
                prebuffer = 0
            else:
                # Pace slightly ahead of nominal real-time (0.985x) anchored to a monotonic
                # deadline so BLE write latency never causes cumulative drift or underruns,
                # while an initial pre-buffer burst builds ~175ms of jitter cushion.
                pace_ratio = base_pace_s / (DEFAULT_SAMPLES_PER_PACKET / 16000.0)
                steady_pace_s = packet_duration_s * 0.985 * pace_ratio
                burst_pace_s = max(0.0, float(self._config.ble_audio_burst_pace_s)) * (
                    spp / DEFAULT_SAMPLES_PER_PACKET
                )
                prebuffer = min(
                    len(packets),
                    max(0, int(self._config.ble_audio_prebuffer_packets)),
                )

            try:
                loop = asyncio.get_running_loop()
                start_t = loop.time()
                for idx, pkt in enumerate(packets):
                    if not self.is_connected:
                        break
                    if steady_pace_s > 0.0 or burst_pace_s > 0.0:
                        if idx < prebuffer:
                            target_t = start_t + idx * burst_pace_s
                        else:
                            target_t = (
                                start_t
                                + prebuffer * burst_pace_s
                                + (idx - prebuffer) * steady_pace_s
                            )
                        delay = target_t - loop.time()
                        if delay > 0.0:
                            await asyncio.sleep(delay)
                    await self.transport.write_audio_down(pkt)
                # Brief tail pause so final WriteNoRsp audio PDU lands before CTRL_RX audio_end
                if steady_pace_s > 0.0 and self.is_connected:
                    await asyncio.sleep(min(0.020, steady_pace_s))
            finally:
                if self.is_connected:
                    await self.send_ctrl(AudioEndMessage(stream_id=sid))

        task = asyncio.create_task(_stream(), name=f"marvin-audio-down-{sid}")
        self._audio_stream_task = task
        try:
            await task
            return True
        except asyncio.CancelledError:
            return False
        finally:
            if self._audio_stream_task is task:
                self._audio_stream_task = None

    async def stream_pcm_audio(
        self,
        pcm_bytes: bytes,
        *,
        stream_id: str | None = None,
        sample_rate: int = 16000,
        auto_record: bool = False,
        conversation_id: str = "",
    ) -> bool:
        """Encode int16 PCM to IMA-ADPCM packets and stream over AUDIO_DOWN with pacing."""
        if not pcm_bytes or not self.is_connected:
            return False
        adpcm_bytes = self.max_audio_payload_bytes
        samples_per_packet = adpcm_bytes * 2
        packets = encode_pcm_stream(pcm_bytes, samples_per_packet=samples_per_packet)
        return await self.stream_adpcm_packets(
            packets,
            stream_id=stream_id,
            sample_rate=sample_rate,
            samples_per_packet=samples_per_packet,
            auto_record=auto_record,
            conversation_id=conversation_id,
        )
