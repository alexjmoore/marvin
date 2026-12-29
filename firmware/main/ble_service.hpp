#pragma once

#include <atomic>
#include <cstddef>
#include <cstdint>
#include <deque>
#include <functional>
#include <string>

#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"
#include "protocol.hpp"

namespace marvin {

class BleService {
 public:
  using AudioDownCallback = std::function<void(const uint8_t* data, size_t len)>;
  using ConnectionCallback = std::function<void(bool connected)>;

  BleService() = default;
  ~BleService() = default;

  BleService(const BleService&) = delete;
  BleService& operator=(const BleService&) = delete;

  bool init();

  void setAudioDownCallback(AudioDownCallback cb);
  void setConnectionCallback(ConnectionCallback cb);

  bool isConnected() const { return connected_.load(); }
  uint16_t mtu() const { return mtu_.load(); }
  size_t maxAttPayload() const {
    const uint16_t m = mtu_.load();
    return (m > 23) ? static_cast<size_t>(m - 3) : 20u;
  }

  // Pops the next reassembled JSON control message received on CTRL_RX.
  // Safe to call from the main UI task.
  bool popCtrlMessage(std::string& out_json);

  // Sends a JSON string over CTRL_TX (auto-chunked according to current MTU).
  bool sendCtrlJson(const std::string& json);

  // Sends a raw framed IMA-ADPCM packet over AUDIO_UP.
  bool sendAudioPacket(const uint8_t* data, size_t len);

  // Updates cached STATUS JSON (served on GATT Read) and optionally notifies.
  bool updateStatus(const std::string& status_json, bool notify);

  // Switches BLE connection interval between fast (15-30ms, latency 0) for
  // active audio/UI and slow (100-200ms, latency 4) for idle power saving.
  void setFastMode(bool fast);

  // Call periodically from main loop to apply deferred connection interval
  // updates once initial GATT discovery settles.
  void poll(uint32_t now_ms);

  // Internal NimBLE callback dispatchers (public for C trampolines).
  int handleGattAccess(uint16_t conn_handle, uint16_t attr_handle,
                       void* ctxt_ptr);
  int handleGapEvent(void* event_ptr);
  void handleSync();
  void handleReset(int reason);

 private:
  void startAdvertising();
  void requestConnParams(bool fast, uint32_t now_ms);
  bool sendNotify(uint16_t val_handle, const uint8_t* data, size_t len);

  SemaphoreHandle_t mutex_ = nullptr;
  std::deque<std::string> rx_queue_;
  proto::ChunkReassembler reassembler_;

  std::string status_cache_ =
      R"({"battery_pct":100,"charging":false,"muted":false,"theme":"cyber_bot","expression":"idle","screen_on":true,"volume":152,"brightness":200,"auto_rotate":true,"rotation":1})";

  AudioDownCallback audio_down_cb_;
  ConnectionCallback conn_cb_;

  std::atomic<bool> initialized_{false};
  std::atomic<bool> connected_{false};
  std::atomic<uint16_t> conn_handle_{0xFFFF};
  std::atomic<uint16_t> mtu_{23};
  std::atomic<bool> ctrl_tx_subscribed_{false};
  std::atomic<bool> audio_up_subscribed_{false};
  std::atomic<bool> status_subscribed_{false};

  uint16_t ctrl_rx_val_handle_ = 0;
  uint16_t ctrl_tx_val_handle_ = 0;
  uint16_t audio_up_val_handle_ = 0;
  uint16_t audio_down_val_handle_ = 0;
  uint16_t status_val_handle_ = 0;
  uint8_t own_addr_type_ = 0;

  std::atomic<bool> desired_fast_mode_{false};
  bool applied_fast_mode_ = false;
  bool conn_params_applied_ = false;
  uint32_t connected_at_ms_ = 0;
  uint32_t last_param_req_ms_ = 0;
};

}  // namespace marvin
