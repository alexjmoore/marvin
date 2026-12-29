#include "ble_service.hpp"

#include <algorithm>
#include <cstring>
#include <vector>

#include "esp_log.h"
#include "esp_timer.h"
#include "freertos/task.h"
#include "host/ble_hs.h"
#include "host/util/util.h"
#include "nimble/nimble_port.h"
#include "nimble/nimble_port_freertos.h"
#include "services/gap/ble_svc_gap.h"
#include "services/gatt/ble_svc_gatt.h"

extern "C" {
void ble_store_config_init(void);
}

namespace marvin {

namespace {

constexpr const char* kTag = "marvin_ble";
constexpr size_t kMaxRxQueueDepth = 24;
constexpr uint32_t kInitialConnUpdateDelayMs = 2500;
constexpr uint32_t kConnParamUpdateCooldownMs = 1500;

BleService* g_ble_instance = nullptr;

// 128-bit UUIDs (reversed byte order for NimBLE).
ble_uuid128_t kServiceUuid = BLE_UUID128_INIT(MARVIN_UUID128_BYTES(0x01));
ble_uuid128_t kCtrlRxUuid = BLE_UUID128_INIT(MARVIN_UUID128_BYTES(0x02));
ble_uuid128_t kCtrlTxUuid = BLE_UUID128_INIT(MARVIN_UUID128_BYTES(0x03));
ble_uuid128_t kAudioUpUuid = BLE_UUID128_INIT(MARVIN_UUID128_BYTES(0x04));
ble_uuid128_t kAudioDownUuid = BLE_UUID128_INIT(MARVIN_UUID128_BYTES(0x05));
ble_uuid128_t kStatusUuid = BLE_UUID128_INIT(MARVIN_UUID128_BYTES(0x06));

uint16_t g_ctrl_rx_handle = 0;
uint16_t g_ctrl_tx_handle = 0;
uint16_t g_audio_up_handle = 0;
uint16_t g_audio_down_handle = 0;
uint16_t g_status_handle = 0;

uint32_t nowMs() {
  return static_cast<uint32_t>(esp_timer_get_time() / 1000ULL);
}

int gattAccessTrampoline(uint16_t conn_handle, uint16_t attr_handle,
                         struct ble_gatt_access_ctxt* ctxt, void* /*arg*/) {
  if (g_ble_instance == nullptr) {
    return BLE_ATT_ERR_UNLIKELY;
  }
  return g_ble_instance->handleGattAccess(conn_handle, attr_handle, ctxt);
}

int gapEventTrampoline(struct ble_gap_event* event, void* /*arg*/) {
  if (g_ble_instance == nullptr) {
    return 0;
  }
  return g_ble_instance->handleGapEvent(event);
}

void bleOnSyncTrampoline() {
  if (g_ble_instance != nullptr) {
    g_ble_instance->handleSync();
  }
}

void bleOnResetTrampoline(int reason) {
  if (g_ble_instance != nullptr) {
    g_ble_instance->handleReset(reason);
  }
}

void nimbleHostTask(void* /*param*/) {
  ESP_LOGI(kTag, "NimBLE host task started");
  nimble_port_run();
  nimble_port_freertos_deinit();
}

const struct ble_gatt_chr_def kMarvinChars[] = {
    {
        .uuid = &kCtrlRxUuid.u,
        .access_cb = gattAccessTrampoline,
        .arg = nullptr,
        .descriptors = nullptr,
        .flags = BLE_GATT_CHR_F_WRITE | BLE_GATT_CHR_F_WRITE_NO_RSP,
        .min_key_size = 0,
        .val_handle = &g_ctrl_rx_handle,
        .cpfd = nullptr,
    },
    {
        .uuid = &kCtrlTxUuid.u,
        .access_cb = gattAccessTrampoline,
        .arg = nullptr,
        .descriptors = nullptr,
        .flags = BLE_GATT_CHR_F_NOTIFY,
        .min_key_size = 0,
        .val_handle = &g_ctrl_tx_handle,
        .cpfd = nullptr,
    },
    {
        .uuid = &kAudioUpUuid.u,
        .access_cb = gattAccessTrampoline,
        .arg = nullptr,
        .descriptors = nullptr,
        .flags = BLE_GATT_CHR_F_NOTIFY,
        .min_key_size = 0,
        .val_handle = &g_audio_up_handle,
        .cpfd = nullptr,
    },
    {
        .uuid = &kAudioDownUuid.u,
        .access_cb = gattAccessTrampoline,
        .arg = nullptr,
        .descriptors = nullptr,
        .flags = BLE_GATT_CHR_F_WRITE_NO_RSP | BLE_GATT_CHR_F_WRITE,
        .min_key_size = 0,
        .val_handle = &g_audio_down_handle,
        .cpfd = nullptr,
    },
    {
        .uuid = &kStatusUuid.u,
        .access_cb = gattAccessTrampoline,
        .arg = nullptr,
        .descriptors = nullptr,
        .flags = BLE_GATT_CHR_F_READ | BLE_GATT_CHR_F_NOTIFY,
        .min_key_size = 0,
        .val_handle = &g_status_handle,
        .cpfd = nullptr,
    },
    {},
};

const struct ble_gatt_svc_def kGattSvcs[] = {
    {
        .type = BLE_GATT_SVC_TYPE_PRIMARY,
        .uuid = &kServiceUuid.u,
        .includes = nullptr,
        .characteristics = kMarvinChars,
    },
    {},
};

}  // namespace

bool BleService::init() {
  if (initialized_.load()) {
    return true;
  }

  mutex_ = xSemaphoreCreateMutex();
  if (mutex_ == nullptr) {
    ESP_LOGE(kTag, "Failed to create BLE mutex");
    return false;
  }

  g_ble_instance = this;

  esp_err_t ret = nimble_port_init();
  if (ret != ESP_OK) {
    ESP_LOGE(kTag, "nimble_port_init failed: %s", esp_err_to_name(ret));
    return false;
  }

  ble_hs_cfg.reset_cb = bleOnResetTrampoline;
  ble_hs_cfg.sync_cb = bleOnSyncTrampoline;
  ble_hs_cfg.store_status_cb = ble_store_util_status_rr;

  // Support optional bonding cleanly without forcing passkey popups.
  ble_hs_cfg.sm_io_cap = BLE_SM_IO_CAP_NO_IO;
  ble_hs_cfg.sm_bonding = 1;
  ble_hs_cfg.sm_sc = 1;
  ble_hs_cfg.sm_mitm = 0;
  ble_hs_cfg.sm_our_key_dist = BLE_SM_PAIR_KEY_DIST_ENC | BLE_SM_PAIR_KEY_DIST_ID;
  ble_hs_cfg.sm_their_key_dist = BLE_SM_PAIR_KEY_DIST_ENC | BLE_SM_PAIR_KEY_DIST_ID;

  ble_svc_gap_init();
  ble_svc_gatt_init();

  int rc = ble_att_set_preferred_mtu(512);
  if (rc != 0) {
    ESP_LOGW(kTag, "ble_att_set_preferred_mtu(512) rc=%d", rc);
  }

  rc = ble_gatts_count_cfg(kGattSvcs);
  if (rc != 0) {
    ESP_LOGE(kTag, "ble_gatts_count_cfg failed: %d", rc);
    return false;
  }

  rc = ble_gatts_add_svcs(kGattSvcs);
  if (rc != 0) {
    ESP_LOGE(kTag, "ble_gatts_add_svcs failed: %d", rc);
    return false;
  }

  rc = ble_svc_gap_device_name_set(proto::kDeviceName);
  if (rc != 0) {
    ESP_LOGW(kTag, "ble_svc_gap_device_name_set failed: %d", rc);
  }

  ble_store_config_init();
  nimble_port_freertos_init(nimbleHostTask);

  initialized_.store(true);
  ESP_LOGI(kTag, "BLE GATT service initialized as '%s'", proto::kDeviceName);
  return true;
}

void BleService::setAudioDownCallback(AudioDownCallback cb) {
  if (mutex_ != nullptr) {
    if (xSemaphoreTake(mutex_, portMAX_DELAY) == pdTRUE) {
      audio_down_cb_ = std::move(cb);
      xSemaphoreGive(mutex_);
    }
  } else {
    audio_down_cb_ = std::move(cb);
  }
}

void BleService::setConnectionCallback(ConnectionCallback cb) {
  if (mutex_ != nullptr) {
    if (xSemaphoreTake(mutex_, portMAX_DELAY) == pdTRUE) {
      conn_cb_ = std::move(cb);
      xSemaphoreGive(mutex_);
    }
  } else {
    conn_cb_ = std::move(cb);
  }
}

bool BleService::popCtrlMessage(std::string& out_json) {
  bool found = false;
  if (mutex_ != nullptr && xSemaphoreTake(mutex_, pdMS_TO_TICKS(10)) == pdTRUE) {
    if (!rx_queue_.empty()) {
      out_json = std::move(rx_queue_.front());
      rx_queue_.pop_front();
      found = true;
    }
    xSemaphoreGive(mutex_);
  }
  return found;
}

bool BleService::sendNotify(uint16_t val_handle, const uint8_t* data, size_t len) {
  if (!connected_.load() || val_handle == 0 || data == nullptr || len == 0) {
    return false;
  }
  const uint16_t handle = conn_handle_.load();
  if (handle == 0xFFFF) {
    return false;
  }

  for (int attempt = 0; attempt < 4; ++attempt) {
    struct os_mbuf* om = ble_hs_mbuf_from_flat(data, static_cast<uint16_t>(len));
    if (om == nullptr) {
      vTaskDelay(pdMS_TO_TICKS(4));
      continue;
    }
    const int rc = ble_gatts_notify_custom(handle, val_handle, om);
    if (rc == 0) {
      return true;
    }
    if (rc == BLE_HS_ENOMEM) {
      vTaskDelay(pdMS_TO_TICKS(5));
      continue;
    }
    ESP_LOGW(kTag, "notify failed handle=%u rc=%d", val_handle, rc);
    return false;
  }
  return false;
}

bool BleService::sendCtrlJson(const std::string& json) {
  if (!connected_.load() || !ctrl_tx_subscribed_.load()) {
    return false;
  }
  const auto chunks = proto::chunkPayload(json, maxAttPayload());
  for (const auto& pkt : chunks) {
    if (!sendNotify(ctrl_tx_val_handle_, pkt.data(), pkt.size())) {
      return false;
    }
  }
  return true;
}

bool BleService::sendAudioPacket(const uint8_t* data, size_t len) {
  if (!connected_.load() || !audio_up_subscribed_.load()) {
    return false;
  }
  return sendNotify(audio_up_val_handle_, data, len);
}

bool BleService::updateStatus(const std::string& status_json, bool notify) {
  if (mutex_ != nullptr && xSemaphoreTake(mutex_, pdMS_TO_TICKS(20)) == pdTRUE) {
    status_cache_ = status_json;
    xSemaphoreGive(mutex_);
  }
  if (notify && connected_.load() && status_subscribed_.load()) {
    return sendNotify(status_val_handle_,
                      reinterpret_cast<const uint8_t*>(status_json.data()),
                      status_json.size());
  }
  return true;
}

void BleService::setFastMode(bool fast) {
  desired_fast_mode_.store(fast);
}

void BleService::poll(uint32_t now_ms) {
  if (!connected_.load()) {
    return;
  }
  const bool want_fast = desired_fast_mode_.load();
  if (!conn_params_applied_) {
    if (now_ms - connected_at_ms_ >= kInitialConnUpdateDelayMs) {
      requestConnParams(want_fast, now_ms);
    }
    return;
  }
  if (want_fast != applied_fast_mode_ &&
      (now_ms - last_param_req_ms_ >= kConnParamUpdateCooldownMs)) {
    requestConnParams(want_fast, now_ms);
  }
}

void BleService::requestConnParams(bool fast, uint32_t now_ms) {
  const uint16_t handle = conn_handle_.load();
  if (!connected_.load() || handle == 0xFFFF) {
    return;
  }

  struct ble_gap_upd_params params = {};
  if (fast) {
    // Active audio/UI: 15ms - 30ms, latency 0 for low-latency streaming.
    params.itvl_min = 12;   // 12 * 1.25ms = 15ms
    params.itvl_max = 24;   // 24 * 1.25ms = 30ms
    params.latency = 0;
    params.supervision_timeout = 400;  // 4.0s
  } else {
    // Idle power-save: 100ms - 200ms, slave latency 4 -> skips 4 empty events!
    params.itvl_min = 80;   // 80 * 1.25ms = 100ms
    params.itvl_max = 160;  // 160 * 1.25ms = 200ms
    params.latency = 4;
    params.supervision_timeout = 600;  // 6.0s
  }
  params.min_ce_len = 0;
  params.max_ce_len = 0;

  const int rc = ble_gap_update_params(handle, &params);
  last_param_req_ms_ = now_ms;
  if (rc == 0) {
    applied_fast_mode_ = fast;
    conn_params_applied_ = true;
    ESP_LOGI(kTag, "Requested %s BLE conn params (itvl %u..%u, lat %u)",
             fast ? "FAST" : "IDLE", params.itvl_min, params.itvl_max,
             params.latency);
  } else {
    ESP_LOGD(kTag, "ble_gap_update_params rc=%d", rc);
  }
}

void BleService::handleSync() {
  ctrl_rx_val_handle_ = g_ctrl_rx_handle;
  ctrl_tx_val_handle_ = g_ctrl_tx_handle;
  audio_up_val_handle_ = g_audio_up_handle;
  audio_down_val_handle_ = g_audio_down_handle;
  status_val_handle_ = g_status_handle;

  int rc = ble_hs_util_ensure_addr(0);
  if (rc != 0) {
    ESP_LOGE(kTag, "ble_hs_util_ensure_addr failed: %d", rc);
    return;
  }

  rc = ble_hs_id_infer_auto(0, &own_addr_type_);
  if (rc != 0) {
    ESP_LOGE(kTag, "ble_hs_id_infer_auto failed: %d", rc);
    return;
  }

  startAdvertising();
}

void BleService::handleReset(int reason) {
  ESP_LOGW(kTag, "NimBLE reset reason=%d", reason);
}

void BleService::startAdvertising() {
  if (connected_.load()) {
    return;
  }

  // Primary ADV packet: Flags + Complete Local Name ("Marvin-CoreS3", 18 bytes <= 31).
  struct ble_hs_adv_fields fields = {};
  fields.flags = BLE_HS_ADV_F_DISC_GEN | BLE_HS_ADV_F_BREDR_UNSUP;
  const char* name = ble_svc_gap_device_name();
  fields.name = reinterpret_cast<const uint8_t*>(name);
  fields.name_len = static_cast<uint8_t>(std::strlen(name));
  fields.name_is_complete = 1;

  int rc = ble_gap_adv_set_fields(&fields);
  if (rc != 0) {
    ESP_LOGE(kTag, "ble_gap_adv_set_fields failed: %d", rc);
    return;
  }

  // Scan Response packet: 128-bit Marvin Service UUID (18 bytes <= 31).
  struct ble_hs_adv_fields rsp_fields = {};
  rsp_fields.uuids128 = &kServiceUuid;
  rsp_fields.num_uuids128 = 1;
  rsp_fields.uuids128_is_complete = 1;

  rc = ble_gap_adv_rsp_set_fields(&rsp_fields);
  if (rc != 0) {
    ESP_LOGE(kTag, "ble_gap_adv_rsp_set_fields failed: %d", rc);
    return;
  }

  // Balanced low-power advertising interval: 100ms - 150ms.
  struct ble_gap_adv_params adv_params = {};
  adv_params.conn_mode = BLE_GAP_CONN_MODE_UND;
  adv_params.disc_mode = BLE_GAP_DISC_MODE_GEN;
  adv_params.itvl_min = 160;  // 100ms
  adv_params.itvl_max = 240;  // 150ms

  rc = ble_gap_adv_start(own_addr_type_, nullptr, BLE_HS_FOREVER, &adv_params,
                         gapEventTrampoline, nullptr);
  if (rc != 0 && rc != BLE_HS_EALREADY) {
    ESP_LOGE(kTag, "ble_gap_adv_start failed: %d", rc);
  } else {
    ESP_LOGI(kTag, "Advertising '%s' (service %s)", proto::kDeviceName,
             proto::kServiceUuidStr);
  }
}

int BleService::handleGattAccess(uint16_t /*conn_handle*/, uint16_t attr_handle,
                                 void* ctxt_ptr) {
  auto* ctxt = static_cast<struct ble_gatt_access_ctxt*>(ctxt_ptr);
  if (ctxt == nullptr) {
    return BLE_ATT_ERR_UNLIKELY;
  }

  if (attr_handle == ctrl_rx_val_handle_ &&
      ctxt->op == BLE_GATT_ACCESS_OP_WRITE_CHR) {
    const uint16_t pkt_len = OS_MBUF_PKTLEN(ctxt->om);
    if (pkt_len == 0 || pkt_len > 516) {
      return BLE_ATT_ERR_INVALID_ATTR_VALUE_LEN;
    }
    uint8_t buf[516];
    uint16_t copied = 0;
    const int rc = ble_hs_mbuf_to_flat(ctxt->om, buf, sizeof(buf), &copied);
    if (rc != 0) {
      return BLE_ATT_ERR_UNLIKELY;
    }

    if (xSemaphoreTake(mutex_, pdMS_TO_TICKS(20)) == pdTRUE) {
      std::string complete_json;
      if (reassembler_.feed(buf, copied, complete_json)) {
        if (rx_queue_.size() >= kMaxRxQueueDepth) {
          rx_queue_.pop_front();
        }
        rx_queue_.push_back(std::move(complete_json));
      }
      xSemaphoreGive(mutex_);
    }
    return 0;
  }

  if (attr_handle == audio_down_val_handle_ &&
      ctxt->op == BLE_GATT_ACCESS_OP_WRITE_CHR) {
    const uint16_t pkt_len = OS_MBUF_PKTLEN(ctxt->om);
    if (pkt_len == 0 || pkt_len > 516) {
      return BLE_ATT_ERR_INVALID_ATTR_VALUE_LEN;
    }
    uint8_t buf[516];
    uint16_t copied = 0;
    const int rc = ble_hs_mbuf_to_flat(ctxt->om, buf, sizeof(buf), &copied);
    if (rc != 0) {
      return BLE_ATT_ERR_UNLIKELY;
    }

    AudioDownCallback cb;
    if (xSemaphoreTake(mutex_, pdMS_TO_TICKS(5)) == pdTRUE) {
      cb = audio_down_cb_;
      xSemaphoreGive(mutex_);
    }
    if (cb) {
      cb(buf, copied);
    }
    return 0;
  }

  if (attr_handle == status_val_handle_ &&
      ctxt->op == BLE_GATT_ACCESS_OP_READ_CHR) {
    std::string snapshot;
    if (xSemaphoreTake(mutex_, pdMS_TO_TICKS(20)) == pdTRUE) {
      snapshot = status_cache_;
      xSemaphoreGive(mutex_);
    }
    const int rc = os_mbuf_append(ctxt->om, snapshot.data(),
                                  static_cast<uint16_t>(snapshot.size()));
    return (rc == 0) ? 0 : BLE_ATT_ERR_INSUFFICIENT_RES;
  }

  return BLE_ATT_ERR_UNLIKELY;
}

int BleService::handleGapEvent(void* event_ptr) {
  auto* event = static_cast<struct ble_gap_event*>(event_ptr);
  if (event == nullptr) {
    return 0;
  }

  switch (event->type) {
    case BLE_GAP_EVENT_CONNECT:
      if (event->connect.status == 0) {
        conn_handle_.store(event->connect.conn_handle);
        connected_.store(true);
        mtu_.store(23);
        ctrl_tx_subscribed_.store(false);
        audio_up_subscribed_.store(false);
        status_subscribed_.store(false);
        connected_at_ms_ = nowMs();
        conn_params_applied_ = false;
        applied_fast_mode_ = false;

        if (xSemaphoreTake(mutex_, pdMS_TO_TICKS(20)) == pdTRUE) {
          reassembler_.reset();
          xSemaphoreGive(mutex_);
        }

        ESP_LOGI(kTag, "BLE connected (handle=%u)", event->connect.conn_handle);

        ConnectionCallback cb;
        if (xSemaphoreTake(mutex_, pdMS_TO_TICKS(10)) == pdTRUE) {
          cb = conn_cb_;
          xSemaphoreGive(mutex_);
        }
        if (cb) cb(true);
      } else {
        ESP_LOGW(kTag, "BLE connect failed status=%d, restarting adv",
                 event->connect.status);
        startAdvertising();
      }
      return 0;

    case BLE_GAP_EVENT_DISCONNECT:
      ESP_LOGI(kTag, "BLE disconnected reason=%d", event->disconnect.reason);
      connected_.store(false);
      conn_handle_.store(0xFFFF);
      mtu_.store(23);
      ctrl_tx_subscribed_.store(false);
      audio_up_subscribed_.store(false);
      status_subscribed_.store(false);
      conn_params_applied_ = false;

      if (xSemaphoreTake(mutex_, pdMS_TO_TICKS(20)) == pdTRUE) {
        reassembler_.reset();
        xSemaphoreGive(mutex_);
      }

      {
        ConnectionCallback cb;
        if (xSemaphoreTake(mutex_, pdMS_TO_TICKS(10)) == pdTRUE) {
          cb = conn_cb_;
          xSemaphoreGive(mutex_);
        }
        if (cb) cb(false);
      }

      startAdvertising();
      return 0;

    case BLE_GAP_EVENT_ADV_COMPLETE:
      startAdvertising();
      return 0;

    case BLE_GAP_EVENT_MTU:
      mtu_.store(event->mtu.value);
      ESP_LOGI(kTag, "BLE MTU updated: %u (max ATT payload=%u)",
               event->mtu.value, static_cast<unsigned>(maxAttPayload()));
      return 0;

    case BLE_GAP_EVENT_SUBSCRIBE: {
      const bool sub = event->subscribe.cur_notify != 0;
      if (event->subscribe.attr_handle == ctrl_tx_val_handle_) {
        ctrl_tx_subscribed_.store(sub);
      } else if (event->subscribe.attr_handle == audio_up_val_handle_) {
        audio_up_subscribed_.store(sub);
      } else if (event->subscribe.attr_handle == status_val_handle_) {
        status_subscribed_.store(sub);
      }
      ESP_LOGI(kTag, "BLE subscribe attr=%u notify=%d",
               event->subscribe.attr_handle, sub ? 1 : 0);
      return 0;
    }

    case BLE_GAP_EVENT_CONN_UPDATE: {
      struct ble_gap_conn_desc desc = {};
      if (ble_gap_conn_find(event->conn_update.conn_handle, &desc) == 0) {
        ESP_LOGI(kTag, "BLE conn updated: itvl=%u (%.2fms), lat=%u, timeout=%u",
                 desc.conn_itvl, desc.conn_itvl * 1.25f, desc.conn_latency,
                 desc.supervision_timeout);
      }
      return 0;
    }

    default:
      return 0;
  }
}

}  // namespace marvin
