#pragma once

#include <cJSON.h>
#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <optional>
#include <string>
#include <vector>

namespace marvin::proto {

// Exact BLE Device Name & 128-bit UUID strings shared with host daemon.
inline constexpr const char* kDeviceName = "Marvin-CoreS3";
inline constexpr const char* kServiceUuidStr = "7b5e0001-4d61-7276-696e-416779424c45";
inline constexpr const char* kCtrlRxUuidStr = "7b5e0002-4d61-7276-696e-416779424c45";
inline constexpr const char* kCtrlTxUuidStr = "7b5e0003-4d61-7276-696e-416779424c45";
inline constexpr const char* kAudioUpUuidStr = "7b5e0004-4d61-7276-696e-416779424c45";
inline constexpr const char* kAudioDownUuidStr = "7b5e0005-4d61-7276-696e-416779424c45";
inline constexpr const char* kStatusUuidStr = "7b5e0006-4d61-7276-696e-416779424c45";

// NimBLE 128-bit UUIDs use reversed (little-endian) byte order:
//   7b5e00XX-4d61-7276-696e-416779424c45
#define MARVIN_UUID128_BYTES(id_byte)                                      \
  0x45, 0x4c, 0x42, 0x79, 0x67, 0x41, 0x6e, 0x69,                          \
  0x76, 0x72, 0x61, 0x4d, (id_byte), 0x00, 0x5e, 0x7b

// Control channel framing flags (byte 0 of CTRL_RX / CTRL_TX notifications/writes).
inline constexpr uint8_t kChunkCont = 0x00;
inline constexpr uint8_t kChunkStart = 0x01;
inline constexpr uint8_t kChunkEnd = 0x02;
inline constexpr uint8_t kChunkSingle = 0x03;

inline constexpr uint32_t kAudioSampleRateHz = 16000;
inline constexpr size_t kMaxCtrlMessageBytes = 8192;

// Reassembles chunked UTF-8 JSON frames from CTRL_RX writes.
class ChunkReassembler {
 public:
  void reset() {
    active_ = false;
    buffer_.clear();
  }

  // Feeds one BLE write packet. Returns true and populates `out_message` when
  // a complete frame is ready.
  bool feed(const uint8_t* data, size_t len, std::string& out_message) {
    if (data == nullptr || len == 0) {
      return false;
    }
    const uint8_t flags = data[0] & 0x03u;
    const char* payload = reinterpret_cast<const char*>(data + 1);
    const size_t payload_len = len - 1;

    if (flags == kChunkSingle) {
      reset();
      if (payload_len > kMaxCtrlMessageBytes) {
        return false;
      }
      out_message.assign(payload, payload_len);
      return true;
    }

    if ((flags & kChunkStart) != 0) {
      buffer_.clear();
      active_ = true;
    }

    if (!active_) {
      return false;
    }

    if (buffer_.size() + payload_len > kMaxCtrlMessageBytes) {
      reset();
      return false;
    }
    buffer_.append(payload, payload_len);

    if ((flags & kChunkEnd) != 0) {
      out_message = std::move(buffer_);
      reset();
      return true;
    }

    return false;
  }

 private:
  bool active_ = false;
  std::string buffer_;
};

// Splits a UTF-8 JSON string into framed BLE chunks fitting `max_att_payload`
// bytes (typically MTU - 3).
inline std::vector<std::vector<uint8_t>> chunkPayload(const std::string& json,
                                                      size_t max_att_payload) {
  std::vector<std::vector<uint8_t>> chunks;
  const size_t att_limit = (max_att_payload < 20) ? 20 : max_att_payload;
  const size_t max_data = att_limit - 1;  // Reserve 1 byte for flags

  if (json.size() <= max_data) {
    std::vector<uint8_t> pkt;
    pkt.reserve(1 + json.size());
    pkt.push_back(kChunkSingle);
    pkt.insert(pkt.end(), json.begin(), json.end());
    chunks.push_back(std::move(pkt));
    return chunks;
  }

  size_t offset = 0;
  while (offset < json.size()) {
    const size_t remaining = json.size() - offset;
    const size_t take = (remaining > max_data) ? max_data : remaining;
    uint8_t flags = kChunkCont;
    if (offset == 0) flags |= kChunkStart;
    if (offset + take >= json.size()) flags |= kChunkEnd;

    std::vector<uint8_t> pkt;
    pkt.reserve(1 + take);
    pkt.push_back(flags);
    pkt.insert(pkt.end(), json.begin() + offset, json.begin() + offset + take);
    chunks.push_back(std::move(pkt));
    offset += take;
  }
  return chunks;
}

enum class CtrlRxType : uint8_t {
  Unknown,
  State,
  ReviewCard,
  ClearReview,
  SetTheme,
  SetSettings,
  AudioStart,
  AudioEnd,
  Toast,
  Ping,
};

struct CtrlRxMessage {
  CtrlRxType type = CtrlRxType::Unknown;

  // "state"
  std::string expression;
  std::string status;
  std::string task;

  // "review_card" / "clear_review"
  std::string id;
  std::string conversation_id;
  std::string title;
  std::string summary;
  std::vector<std::string> actions;
  bool speak = false;

  // "set_theme"
  std::string theme;

  // "set_settings" (all fields optional for partial updates)
  std::optional<std::string> settings_theme;
  std::optional<uint8_t> settings_volume;
  std::optional<bool> settings_muted;
  std::optional<uint8_t> settings_brightness;
  std::optional<uint32_t> settings_dim_timeout_s;
  std::optional<uint32_t> settings_sleep_timeout_s;
  std::optional<bool> settings_auto_rotate;
  std::optional<uint8_t> settings_rotation;
  std::optional<uint32_t> settings_vad_silence_ms;

  // "audio_start" / "audio_end"
  std::string stream_id;
  uint32_t sample_rate = kAudioSampleRateHz;
  bool auto_record = false;

  // "toast"
  std::string text;

  // "ping"
  int64_t ts = 0;
};

namespace detail {

inline std::string getString(const cJSON* obj, const char* key,
                             const char* fallback = "") {
  const cJSON* item = cJSON_GetObjectItemCaseSensitive(obj, key);
  if (cJSON_IsString(item) && item->valuestring != nullptr) {
    return std::string(item->valuestring);
  }
  return std::string(fallback);
}

inline bool getBool(const cJSON* obj, const char* key, bool fallback = false) {
  const cJSON* item = cJSON_GetObjectItemCaseSensitive(obj, key);
  if (cJSON_IsBool(item)) {
    return cJSON_IsTrue(item);
  }
  return fallback;
}

inline int64_t getInt64(const cJSON* obj, const char* key, int64_t fallback = 0) {
  const cJSON* item = cJSON_GetObjectItemCaseSensitive(obj, key);
  if (cJSON_IsNumber(item)) {
    return static_cast<int64_t>(item->valuedouble);
  }
  return fallback;
}

inline std::string getStringOrNumber(const cJSON* obj, const char* key,
                                     const char* fallback = "") {
  const cJSON* item = cJSON_GetObjectItemCaseSensitive(obj, key);
  if (cJSON_IsString(item) && item->valuestring != nullptr) {
    return std::string(item->valuestring);
  }
  if (cJSON_IsNumber(item)) {
    return std::to_string(static_cast<int64_t>(item->valuedouble));
  }
  return std::string(fallback);
}

inline uint32_t getUInt32(const cJSON* obj, const char* key, uint32_t fallback = 0) {
  const cJSON* item = cJSON_GetObjectItemCaseSensitive(obj, key);
  if (cJSON_IsNumber(item) && item->valuedouble >= 0.0) {
    return static_cast<uint32_t>(item->valuedouble);
  }
  return fallback;
}

inline std::string dumpAndFree(cJSON* root) {
  if (root == nullptr) {
    return "{}";
  }
  char* raw = cJSON_PrintUnformatted(root);
  cJSON_Delete(root);
  if (raw == nullptr) {
    return "{}";
  }
  std::string result(raw);
  cJSON_free(raw);
  return result;
}

}  // namespace detail

inline bool parseCtrlRx(const std::string& json, CtrlRxMessage& out) {
  out = CtrlRxMessage{};
  cJSON* root = cJSON_ParseWithLength(json.c_str(), json.size());
  if (root == nullptr || !cJSON_IsObject(root)) {
    if (root != nullptr) cJSON_Delete(root);
    return false;
  }

  const std::string type_str = detail::getString(root, "type");
  if (type_str == "state") {
    out.type = CtrlRxType::State;
    out.expression = detail::getString(root, "expression");
    out.status = detail::getString(root, "status");
    out.task = detail::getString(root, "task");
  } else if (type_str == "review_card") {
    out.type = CtrlRxType::ReviewCard;
    out.id = detail::getString(root, "id");
    out.conversation_id = detail::getString(root, "conversation_id");
    out.title = detail::getString(root, "title");
    out.summary = detail::getString(root, "summary");
    out.speak = detail::getBool(root, "speak", false);
    const cJSON* actions = cJSON_GetObjectItemCaseSensitive(root, "actions");
    if (cJSON_IsArray(actions)) {
      const cJSON* act = nullptr;
      cJSON_ArrayForEach(act, actions) {
        if (cJSON_IsString(act) && act->valuestring != nullptr) {
          out.actions.emplace_back(act->valuestring);
        }
      }
    }
  } else if (type_str == "clear_review") {
    out.type = CtrlRxType::ClearReview;
    out.id = detail::getString(root, "id");
  } else if (type_str == "set_theme") {
    out.type = CtrlRxType::SetTheme;
    out.theme = detail::getString(root, "theme");
  } else if (type_str == "set_settings") {
    out.type = CtrlRxType::SetSettings;
    if (const cJSON* it = cJSON_GetObjectItemCaseSensitive(root, "theme");
        cJSON_IsString(it) && it->valuestring != nullptr) {
      out.settings_theme = std::string(it->valuestring);
    }
    if (const cJSON* it = cJSON_GetObjectItemCaseSensitive(root, "volume");
        cJSON_IsNumber(it)) {
      const int v = std::clamp(static_cast<int>(it->valuedouble), 0, 255);
      out.settings_volume = static_cast<uint8_t>(v);
    }
    if (const cJSON* it = cJSON_GetObjectItemCaseSensitive(root, "muted");
        cJSON_IsBool(it)) {
      out.settings_muted = cJSON_IsTrue(it);
    }
    if (const cJSON* it = cJSON_GetObjectItemCaseSensitive(root, "brightness");
        cJSON_IsNumber(it)) {
      const int v = std::clamp(static_cast<int>(it->valuedouble), 10, 255);
      out.settings_brightness = static_cast<uint8_t>(v);
    }
    if (const cJSON* it = cJSON_GetObjectItemCaseSensitive(root, "dim_timeout_s");
        cJSON_IsNumber(it)) {
      const int v = std::clamp(static_cast<int>(it->valuedouble), 5, 600);
      out.settings_dim_timeout_s = static_cast<uint32_t>(v);
    }
    if (const cJSON* it = cJSON_GetObjectItemCaseSensitive(root, "sleep_timeout_s");
        cJSON_IsNumber(it)) {
      const int v = std::clamp(static_cast<int>(it->valuedouble), 0, 1800);
      out.settings_sleep_timeout_s = static_cast<uint32_t>(v);
    }
    if (const cJSON* it = cJSON_GetObjectItemCaseSensitive(root, "auto_rotate");
        cJSON_IsBool(it)) {
      out.settings_auto_rotate = cJSON_IsTrue(it);
    }
    if (const cJSON* it = cJSON_GetObjectItemCaseSensitive(root, "rotation");
        cJSON_IsNumber(it)) {
      const int v = std::clamp(static_cast<int>(it->valuedouble), 0, 3);
      out.settings_rotation = static_cast<uint8_t>(v);
    }
    if (const cJSON* it = cJSON_GetObjectItemCaseSensitive(root, "vad_silence_ms");
        cJSON_IsNumber(it)) {
      const int v = std::clamp(static_cast<int>(it->valuedouble), 500, 4000);
      out.settings_vad_silence_ms = static_cast<uint32_t>(v);
    }
  } else if (type_str == "audio_start") {
    out.type = CtrlRxType::AudioStart;
    out.stream_id = detail::getStringOrNumber(root, "stream_id", "");
    out.sample_rate = detail::getUInt32(root, "sample_rate", kAudioSampleRateHz);
    out.auto_record = detail::getBool(root, "auto_record", false);
    out.conversation_id = detail::getString(root, "conversation_id");
  } else if (type_str == "audio_end") {
    out.type = CtrlRxType::AudioEnd;
    out.stream_id = detail::getStringOrNumber(root, "stream_id", "");
  } else if (type_str == "toast") {
    out.type = CtrlRxType::Toast;
    out.text = detail::getString(root, "text");
  } else if (type_str == "ping") {
    out.type = CtrlRxType::Ping;
    out.ts = detail::getInt64(root, "ts", 0);
  } else {
    out.type = CtrlRxType::Unknown;
    cJSON_Delete(root);
    return false;
  }

  cJSON_Delete(root);
  return true;
}

// CTRL_TX JSON builders (CoreS3 -> PC).
inline std::string makeTalkRequest(const std::string& conversation_id) {
  cJSON* root = cJSON_CreateObject();
  cJSON_AddStringToObject(root, "type", "talk_request");
  cJSON_AddStringToObject(root, "conversation_id", conversation_id.c_str());
  return detail::dumpAndFree(root);
}

inline std::string makeVoiceStart(const std::string& stream_id, uint32_t sample_rate,
                                  const std::string& conversation_id) {
  cJSON* root = cJSON_CreateObject();
  cJSON_AddStringToObject(root, "type", "voice_start");
  cJSON_AddStringToObject(root, "stream_id", stream_id.c_str());
  cJSON_AddNumberToObject(root, "sample_rate", static_cast<double>(sample_rate));
  cJSON_AddStringToObject(root, "conversation_id", conversation_id.c_str());
  return detail::dumpAndFree(root);
}

inline std::string makeVoiceEnd(const std::string& stream_id, const char* reason) {
  cJSON* root = cJSON_CreateObject();
  cJSON_AddStringToObject(root, "type", "voice_end");
  cJSON_AddStringToObject(root, "stream_id", stream_id.c_str());
  cJSON_AddStringToObject(root, "reason", reason != nullptr ? reason : "user_stop");
  return detail::dumpAndFree(root);
}

inline std::string makeVoiceCancel(const std::string& stream_id) {
  cJSON* root = cJSON_CreateObject();
  cJSON_AddStringToObject(root, "type", "voice_cancel");
  cJSON_AddStringToObject(root, "stream_id", stream_id.c_str());
  return detail::dumpAndFree(root);
}

inline std::string makeReviewAction(const std::string& id,
                                    const std::string& conversation_id,
                                    const char* action,
                                    const std::string& text = "") {
  cJSON* root = cJSON_CreateObject();
  cJSON_AddStringToObject(root, "type", "review_action");
  cJSON_AddStringToObject(root, "id", id.c_str());
  cJSON_AddStringToObject(root, "conversation_id", conversation_id.c_str());
  cJSON_AddStringToObject(root, "action", action != nullptr ? action : "dismiss");
  cJSON_AddStringToObject(root, "text", text.c_str());
  return detail::dumpAndFree(root);
}

inline std::string makeThemeChanged(const char* theme) {
  cJSON* root = cJSON_CreateObject();
  cJSON_AddStringToObject(root, "type", "theme_changed");
  cJSON_AddStringToObject(root, "theme", theme != nullptr ? theme : "cyber_bot");
  return detail::dumpAndFree(root);
}

inline std::string makeMuteChanged(bool muted) {
  cJSON* root = cJSON_CreateObject();
  cJSON_AddStringToObject(root, "type", "mute_changed");
  cJSON_AddBoolToObject(root, "muted", muted);
  return detail::dumpAndFree(root);
}

inline std::string makeWake() {
  cJSON* root = cJSON_CreateObject();
  cJSON_AddStringToObject(root, "type", "wake");
  return detail::dumpAndFree(root);
}

inline std::string makePong(int64_t ts) {
  cJSON* root = cJSON_CreateObject();
  cJSON_AddStringToObject(root, "type", "pong");
  cJSON_AddNumberToObject(root, "ts", static_cast<double>(ts));
  return detail::dumpAndFree(root);
}

// STATUS characteristic telemetry JSON.
inline std::string makeStatusJson(int battery_pct, bool charging, bool muted,
                                  const char* theme, const char* expression,
                                  bool screen_on, uint8_t volume = 152,
                                  uint8_t brightness = 200,
                                  bool auto_rotate = true,
                                  uint8_t rotation = 1) {
  cJSON* root = cJSON_CreateObject();
  cJSON_AddNumberToObject(root, "battery_pct", battery_pct);
  cJSON_AddBoolToObject(root, "charging", charging);
  cJSON_AddBoolToObject(root, "muted", muted);
  cJSON_AddStringToObject(root, "theme", theme != nullptr ? theme : "cyber_bot");
  cJSON_AddStringToObject(root, "expression", expression != nullptr ? expression : "idle");
  cJSON_AddBoolToObject(root, "screen_on", screen_on);
  cJSON_AddNumberToObject(root, "volume", static_cast<int>(volume));
  cJSON_AddNumberToObject(root, "brightness", static_cast<int>(brightness));
  cJSON_AddBoolToObject(root, "auto_rotate", auto_rotate);
  cJSON_AddNumberToObject(root, "rotation", static_cast<int>(rotation));
  return detail::dumpAndFree(root);
}

}  // namespace marvin::proto
