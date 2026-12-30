import json
import os
import ssl
import sys
import time
import threading
import urllib.request
import urllib.error
import tkinter as tk
from tkinter import ttk, messagebox, scrolledtext
import paho.mqtt.client as mqtt
import websocket


VERSION = "v0.83"


def _get_base_dir():
    """回傳要去找設定檔的資料夾。

    - 直接執行 .py：跟 .py 檔案同一層，方便開發時使用。
    - 封裝成 Windows 單一 exe：sys.executable 就是使用者看到的那個 .exe，同一層即可。
    - 封裝成 macOS .app：sys.executable 實際指向 .app/Contents/MacOS/<n>，
      要往上跳三層（MacOS -> Contents -> .app 本身 -> .app 所在的資料夾），
      這樣設定檔才會跟 .app 放在同一層，使用者直接看得到、放得到，
      不用鑽進 App 包內部。
    """
    if getattr(sys, "frozen", False):
        exe_dir = os.path.dirname(os.path.abspath(sys.executable))
        if sys.platform == "darwin" and "Contents/MacOS" in exe_dir:
            return os.path.abspath(os.path.join(exe_dir, "../../.."))
        return exe_dir
    return os.path.dirname(os.path.abspath(__file__))


_BASE_DIR = _get_base_dir()
CONFIG_PATH = os.path.join(_BASE_DIR, "fms_tester_config.json")


def load_external_config():
    """從程式（或 exe/app）同層的 fms_tester_config.json 讀取 broker 連線資訊。
    找不到檔案或格式錯誤時回傳空字典，UI 會照舊使用空白欄位，由使用者手動輸入。"""
    if not os.path.exists(CONFIG_PATH):
        return {}
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


_EXTERNAL_CONFIG = load_external_config()

# --- 預設組態設定（優先從 fms_tester_config.json 載入，找不到才用這裡的預設值） ---
DEFAULT_MQTT_HOST    = _EXTERNAL_CONFIG.get("mqtt_host", "emqx-stage.hino-itraq.com.tw")
DEFAULT_MQTT_PORT    = _EXTERNAL_CONFIG.get("mqtt_port", 8883)
DEFAULT_MQTT_USER    = _EXTERNAL_CONFIG.get("mqtt_user", "")
DEFAULT_MQTT_PASS    = _EXTERNAL_CONFIG.get("mqtt_pass", "")
DEFAULT_WS_URL       = _EXTERNAL_CONFIG.get("ws_url", "wss://mqtt-gateway-stage.hino-itraq.com.tw/ws")
DEFAULT_API_BASE_URL = _EXTERNAL_CONFIG.get("api_base_url", "https://mqtt-gateway-stage.hino-itraq.com.tw")
DEFAULT_DEVICE_ID    = "111112222239999"
DEFAULT_TOPIC_TEMPLATE = _EXTERNAL_CONFIG.get("topic_template", "v1/remote-start/status/{device_id}")
DEFAULT_FMS3_API_URL  = _EXTERNAL_CONFIG.get("fms3_api_base_url", "https://stage.hino-itraq.com.tw/api")
DEFAULT_LOGIN_NAME    = _EXTERNAL_CONFIG.get("login_name", "")      # 密碼不會從設定檔讀取，只能在畫面上輸入
DEFAULT_API_KEY       = _EXTERNAL_CONFIG.get("fms3_api_key", "")
DEFAULT_OPERATOR_ID   = _EXTERNAL_CONFIG.get("operator_id", "sim-tester")
DEFAULT_OPERATOR_NAME = _EXTERNAL_CONFIG.get("operator_name", "模擬操作者")
DEFAULT_CAR_NO        = _EXTERNAL_CONFIG.get("car_no", "SIM-0001")

# 自動播放每個步驟之間的延遲秒數
AUTO_PLAY_STEP_DELAY = 1.5

# 點火確認逾時用盡情境的等待秒數：gateway 預設 20 秒 x 3 次 = 60 秒，多留 10 秒緩衝。
# stage 的 ConfigMap 若調整過逾時設定，請依實際值修改。
IGNITION_EXHAUST_WAIT_SECONDS = 70

# 熄火狀態未知情境：gateway 預設「進入熄火中」後 3 分鐘（180 秒）仍未收到 TBOX 熄火確認，多留 10 秒緩衝。
ENGINE_OFF_UNKNOWN_WAIT_SECONDS = 190
# SRDT 無回應情境：gateway 預設 4 分鐘（240 秒）內 SRDT 完全沒有回報，多留 10 秒緩衝。
SRDT_NO_RESPONSE_WAIT_SECONDS = 250

# 絕對不可對它發送任何資料的 IMEI（韌體組正在使用的測試配對）。
BLOCKED_IMEIS = {
    "111111111111133": "韌體組測試用 TBOX",
    "865031065404823": "韌體組測試用 SRDT",
}

# 五項檢查（對應 unified.details.checks）
CHECK_LABELS = [
    ("door_lock", "門鎖"),
    ("door_closed", "車門關閉"),
    ("key_removed", "鑰匙拔除"),
    ("battery_ok", "電瓶"),
    ("handbrake_ok", "手煞車"),
]
CHECK_COLORS = {"PASS": "#2F855A", "FAIL": "#C53030", "UNKNOWN": "#A0AEC0"}

ENGINE_TEXT = {
    "ON": "運轉中 (ON)",
    "OFF": "熄火 (OFF)",
    "STARTING": "啟動中 (STARTING)",
    "STOPPING": "熄火中 (STOPPING)",
}

MODE_GATEWAY = "直連 gateway（以 SRDT 操作，不經權限與配對檢查）"
MODE_FMS3 = "經由 fms3_api（以 TBOX 操作，與前端相同）"

# fms3_api 的錯誤碼（status）
FMS3_ERROR_HINTS = {
    "4001001": "缺少必要參數",
    "4001002": "參數格式不正確（IMEI 需為 15 碼數字）",
    "4033010": "設備不存在（device 查無此 IMEI，或 gateway 找不到設備）",
    "4033002": "設備未開通（device_open 無資料）",
    "4033012": "查無 TBOX 與 SRDT 的配對（device_pairing 無 ACTIVE 配對）",
    "4037001": "MQTT Gateway 連線失敗",
    "4037002": "指令發佈失敗",
    "4037003": "設備目前離線",
    "4037004": "等待車機回應逾時",
    "4037005": "遠端啟動失敗（其他原因，見訊息）",
    "4037006": "該車已有進行中的遠端啟動",
    "4037007": "前一筆遠端啟動尚未確認熄火，暫不可重新啟動（送「E. TBOX 熄火確認」或按「人工排除」）",
}
# 情境步驟用 gateway 代碼描述「預期被拒絕」，經由 fms3_api 時換算成對應的 fms3 代碼
GATEWAY_TO_FMS3_CODE = {"4003": "4033010", "4005": "4037006", "4006": "4037007"}

# gateway 的錯誤代碼提示（returnCode）
ERROR_HINTS = {
    "4005": "該車已有進行中的遠端啟動",
    "4006": "前一筆遠端啟動尚未確認熄火，暫不可重新啟動（送「E. TBOX 熄火確認」或按「人工排除」）",
}


# =============================================================================
# 純函式：封包產生（不依賴 UI，方便單獨檢驗）
# =============================================================================

def build_presets(device_id, sid, now_ts, tbox_imei=None):
    """產生所有流程步驟的 Inform 封包。

    device_id: SRDT IMEI（也是 MQTT topic 使用的 device id）
    tbox_imei: TBOX IMEI；未填時沿用 PoC 做法（與 SRDT 同號）
    """
    tbox_id = tbox_imei or device_id
    return {
        # ── 正常流程 ──────────────────────────────────────────────────
        # A. SRDT 前置檢查通過（info 0x00000001 = SRDT_PRCHECK_OK）
        "PRECHECK_OK": {
            "sid": sid, "time": now_ts, "srdt_imei": device_id,
            "info": "0x00000001",
            "status": {
                "alarm": 1, "lock": 1, "door_open": 0,
                "key": 0, "brake": 0, "acc_ign": 0,
                "eng_start": 0, "start_time": 0
            }
        },
        # B. SRDT ACC 已 ON（info 0x00000040 = ACC_ON_ALREADY）
        "ACC_IGN_ON": {
            "sid": sid, "time": now_ts, "srdt_imei": device_id,
            "info": "0x00000040",
            "status": {
                "alarm": 1, "lock": 1, "door_open": 0,
                "key": 0, "brake": 0, "acc_ign": 1,
                "eng_start": 0, "start_time": now_ts
            }
        },
        # Gate2. TBOX 開機回報（ACC ON 後 TBOX 才開機，回報手煞車/電壓）
        "TBOX_GATE2": {
            "sid": sid, "time": now_ts, "tbox_imei": tbox_id,
            "info": "GOT_REMOTE_CHECK_TASK",
            "status": {"acc_status": 1, "handbrake": 1, "battery": 23.5},
            "can": {"totalMileage": 12500, "fuelLevel": 75, "rpm": 0, "dtc": []}
        },
        # C. SRDT 引擎已點火（info 0x00002000 = ENG_START_ALREADY）
        "ENG_START": {
            "sid": sid, "time": now_ts, "srdt_imei": device_id,
            "info": "0x00002000",
            "status": {
                "alarm": 1, "lock": 1, "door_open": 0,
                "key": 0, "brake": 0, "acc_ign": 1,
                "eng_start": 1, "start_time": now_ts - 30
            }
        },
        # C+. TBOX 確認引擎轉速（帶 RPM 的完整車況，觸發檢查判定）
        "TBOX_ENGINE_CONFIRM": {
            "sid": sid, "time": now_ts, "tbox_imei": tbox_id,
            "info": "PUB_CAR_STATUS_INFO",
            "status": {"acc_status": 1, "handbrake": 1, "battery": 23.8},
            "can": {"totalMileage": 12500, "fuelLevel": 75, "rpm": 800, "dtc": []}
        },
        # D. 正常熄火（info 0x00040000 = ACC_ENG_OFF_BY_CMD）
        "SHUTDOWN_CMD": {
            "sid": sid, "time": now_ts, "srdt_imei": device_id,
            "info": "0x00040000",
            "status": {
                "alarm": 1, "lock": 1, "door_open": 0,
                "key": 0, "brake": 0, "acc_ign": 0,
                "eng_start": 0, "start_time": now_ts - 120
            }
        },

        # ── 失敗 / 異常情境 ───────────────────────────────────────────
        # A-失. 車門未關（info 0x00000004 = SRDT_PRCHECK_FAIL_DOOR_OPEN）
        "PRECHECK_FAIL_DOOR": {
            "sid": sid, "time": now_ts, "srdt_imei": device_id,
            "info": "0x00000004",
            "status": {
                "alarm": 1, "lock": 1, "door_open": 1,
                "key": 0, "brake": 0, "acc_ign": 0,
                "eng_start": 0, "start_time": 0
            }
        },
        # A-失. 鑰匙插入（info 0x00000008 = SRDT_PRCHECK_FAIL_KEY_INSERTED）
        "PRECHECK_FAIL_KEY": {
            "sid": sid, "time": now_ts, "srdt_imei": device_id,
            "info": "0x00000008",
            "status": {
                "alarm": 1, "lock": 1, "door_open": 0,
                "key": 1, "brake": 0, "acc_ign": 0,
                "eng_start": 0, "start_time": 0
            }
        },
        # B-失. 解鎖失敗（info 0x00000080 = ACC_FAIL_DEALARM_UNLOCK）
        "ACC_FAIL_DEALARM": {
            "sid": sid, "time": now_ts, "srdt_imei": device_id,
            "info": "0x00000080",
            "status": {
                "alarm": 1, "lock": 1, "door_open": 0,
                "key": 0, "brake": 0, "acc_ign": 0,
                "eng_start": 0, "start_time": 0
            }
        },
        # C-失. 引擎啟動失敗—車門開啟（info 0x00008000 = ENG_FAIL_DOOR_OPEN）
        "ENG_FAIL_DOOR": {
            "sid": sid, "time": now_ts, "srdt_imei": device_id,
            "info": "0x00008000",
            "status": {
                "alarm": 0, "lock": 0, "door_open": 1,
                "key": 0, "brake": 0, "acc_ign": 0,
                "eng_start": 0, "start_time": now_ts - 60
            }
        },
        # Gate2-失. TBOX 低電壓（電瓶 11V）
        "TBOX_LOW_BATTERY": {
            "sid": sid, "time": now_ts, "tbox_imei": tbox_id,
            "info": "GOT_REMOTE_CHECK_TASK",
            "status": {"acc_status": 1, "handbrake": 1, "battery": 11.0},
            "can": {"totalMileage": 12500, "fuelLevel": 30, "rpm": 0, "dtc": []}
        },
        # D-異. SRDT 逾時自動熄火（info 0x00080000 = ACC_ENG_OFF_BY_TIMEOUT）
        "SHUTDOWN_TIMEOUT": {
            "sid": sid, "time": now_ts, "srdt_imei": device_id,
            "info": "0x00080000",
            "status": {
                "alarm": 1, "lock": 1, "door_open": 0,
                "key": 0, "brake": 0, "acc_ign": 0,
                "eng_start": 0, "start_time": now_ts - 420
            }
        },
        # E. TBOX 熄火確認（PUB_CAR_STATUS_OFF_INFO）
        # 讓 can_restart 從 false 變成 true；必須在 Session 進入終態之後發送才有效果。
        "TBOX_ENGINE_OFF": {
            "sid": sid, "time": now_ts, "tbox_imei": tbox_id,
            "info": "PUB_CAR_STATUS_OFF_INFO",
            "status": {"acc_status": 0, "handbrake": 1, "battery": 23.5},
            "can": {"totalMileage": 12500, "fuelLevel": 75, "rpm": 0, "dtc": []}
        },
        # E'. TBOX 熄火確認（低電壓版，電瓶 11V；用於低電壓情境，避免燈號被正常電壓蓋掉）
        "TBOX_ENGINE_OFF_LOW": {
            "sid": sid, "time": now_ts, "tbox_imei": tbox_id,
            "info": "PUB_CAR_STATUS_OFF_INFO",
            "status": {"acc_status": 0, "handbrake": 1, "battery": 11.0},
            "can": {"totalMileage": 12500, "fuelLevel": 30, "rpm": 0, "dtc": []}
        },
    }


# =============================================================================
# 情境（A 類）。每個步驟為下列其中一種 tuple：
#   ("create", 說明)                       建立 Session（呼叫 gateway remote-start API）
#   ("create", 說明, "4006")               建立 Session，預期被 gateway 以該 returnCode 拒絕
#   ("mqtt", preset 代號, 說明)            發送一筆 Inform 封包
#   ("release", 說明)                      人工排除（呼叫 gateway release API）
#   ("wait", 秒數, 說明)                   等待（畫面上可觀察狀態）
# expect 為「預期畫面」，已用 gateway 狀態機實際重播驗證過（見情境對照表）。
# =============================================================================

SCENARIOS = [
    {
        "key": "success_full",
        "title": "1. 成功完整流程（含「熄火中」→ 可重啟）",
        "steps": [
            ("create", "建立 Session"),
            ("mqtt", "PRECHECK_OK", "A. 前置檢查通過"),
            ("mqtt", "ACC_IGN_ON", "B. ACC 已 ON"),
            ("mqtt", "TBOX_GATE2", "Gate2. TBOX 開機回報"),
            ("mqtt", "ENG_START", "C. 引擎已點火"),
            ("mqtt", "TBOX_ENGINE_CONFIRM", "C+. TBOX 車況確認（RPM 800）"),
            ("mqtt", "SHUTDOWN_CMD", "D. 正常熄火（SRDT 回報）"),
            ("wait", 4, "觀察「熄火中」（TBOX 尚未確認熄火）"),
            ("mqtt", "TBOX_ENGINE_OFF", "E. TBOX 熄火確認"),
        ],
        "expect": "啟動前檢查中（橘）→ 車輛啟動中（綠，頂欄「運轉中」）→ 檢查結果正常（綠）。送 D 之後引擎變「熄火中」、頂欄「熄火中」、可否重啟＝不可；送 E 之後頂欄「已熄火」、可否重啟＝可。五項檢查燈號隨步驟逐步轉綠。",
    },
    {
        "key": "precheck_door",
        "title": "2. 前置檢查失敗：車門未關",
        "steps": [
            ("create", "建立 Session"),
            ("mqtt", "PRECHECK_FAIL_DOOR", "A-失. 車門未關"),
        ],
        "expect": "啟動失敗（紅），失敗原因：偵測到車門開啟；「車門關閉」燈號紅；可否重啟＝可（車輛從未通電，不需等熄火確認）。",
    },
    {
        "key": "precheck_key",
        "title": "3. 前置檢查失敗：鑰匙插入",
        "steps": [
            ("create", "建立 Session"),
            ("mqtt", "PRECHECK_FAIL_KEY", "A-失. 鑰匙插入"),
        ],
        "expect": "啟動失敗（紅），失敗原因：偵測到鑰匙被插入；「鑰匙拔除」燈號紅；可否重啟＝可。",
    },
    {
        "key": "acc_fail",
        "title": "4. ACC 解鎖失敗（失敗文案產品尚未定義）",
        "steps": [
            ("create", "建立 Session"),
            ("mqtt", "PRECHECK_OK", "A. 前置檢查通過"),
            ("mqtt", "ACC_FAIL_DEALARM", "B-失. 解鎖失敗"),
        ],
        "expect": "啟動失敗（紅），失敗原因為通用文案「無法啟動您的車輛」（產品尚未定義此情況的文案）；「門鎖」燈號紅；可否重啟＝可。",
    },
    {
        "key": "low_battery",
        "title": "5. TBOX 低電壓（電瓶燈號 FAIL）",
        "steps": [
            ("create", "建立 Session"),
            ("mqtt", "PRECHECK_OK", "A. 前置檢查通過"),
            ("mqtt", "ACC_IGN_ON", "B. ACC 已 ON"),
            ("mqtt", "TBOX_LOW_BATTERY", "Gate2-失. TBOX 低電壓"),
            ("mqtt", "SHUTDOWN_CMD", "D. 熄火（SRDT 回報）"),
            ("wait", 3, "觀察狀態"),
            ("mqtt", "TBOX_ENGINE_OFF_LOW", "E. TBOX 熄火確認（電壓仍為 11V）"),
        ],
        "expect": "TBOX 回報後直接啟動失敗（紅），失敗原因：電瓶電量不足；「電瓶」燈號紅；頂欄「熄火中」且不可重啟（TBOX 已通電，需等熄火確認）；送 E 之後頂欄「已熄火」、可否重啟＝可。",
    },
    {
        "key": "eng_fail_door",
        "title": "6. 引擎啟動失敗（點火時車門被打開）→ 緊急熄火",
        "steps": [
            ("create", "建立 Session"),
            ("mqtt", "PRECHECK_OK", "A. 前置檢查通過"),
            ("mqtt", "ACC_IGN_ON", "B. ACC 已 ON"),
            ("mqtt", "TBOX_GATE2", "Gate2. TBOX 開機回報"),
            ("mqtt", "ENG_FAIL_DOOR", "C-失. 引擎啟動失敗（車門開啟）"),
            ("wait", 3, "觀察狀態（熄火中）"),
            ("mqtt", "TBOX_ENGINE_OFF", "E. TBOX 熄火確認"),
        ],
        "expect": "發生異常，緊急熄火（紅），失敗原因：偵測到車門開啟；「門鎖」「車門關閉」燈號紅；頂欄「熄火中」、不可重啟；送 E 之後可重啟。",
    },
    {
        "key": "ignition_exhausted",
        "title": "7. 點火確認逾時用盡 → 啟動失敗（約 70 秒）",
        "steps": [
            ("create", "建立 Session"),
            ("mqtt", "PRECHECK_OK", "A. 前置檢查通過"),
            ("mqtt", "ACC_IGN_ON", "B. ACC 已 ON"),
            ("mqtt", "TBOX_GATE2", "Gate2. TBOX 開機回報"),
            ("mqtt", "ENG_START", "C. 引擎已點火（之後不再送 TBOX 車況）"),
            ("wait", IGNITION_EXHAUST_WAIT_SECONDS, "等待 gateway 重發點火指令並用盡次數（觀察「點火嘗試次數」）"),
            ("mqtt", "TBOX_ENGINE_OFF", "E. TBOX 熄火確認"),
        ],
        "expect": "約 60 秒內「點火嘗試次數」由 1 增加到 3；用盡後顯示啟動失敗（紅），失敗原因為通用文案「無法啟動您的車輛」，頂欄「熄火中」、不可重啟；送 E 之後可重啟。（等待時間依 gateway 設定，預設 20 秒 x 3 次）",
    },
    {
        "key": "restart_blocked",
        "title": "8. 熄火未確認又重發 → 被擋(4006) → 人工排除 → 可重發",
        "steps": [
            ("create", "建立 Session"),
            ("mqtt", "PRECHECK_OK", "A. 前置檢查通過"),
            ("mqtt", "ACC_IGN_ON", "B. ACC 已 ON"),
            ("mqtt", "TBOX_GATE2", "Gate2. TBOX 開機回報"),
            ("mqtt", "ENG_START", "C. 引擎已點火"),
            ("mqtt", "TBOX_ENGINE_CONFIRM", "C+. TBOX 車況確認"),
            ("mqtt", "SHUTDOWN_CMD", "D. 正常熄火（TBOX 尚未確認）"),
            ("create", "再次建立 Session（預期被擋）", "4006"),
            ("release", "人工排除"),
            ("create", "再次建立 Session（排除後應成功）"),
        ],
        "expect": "送完 D 後可否重啟＝不可；再次建立 Session 被 gateway 拒絕（日誌顯示 returnCode 4006）；人工排除後可否重啟＝可、頂欄「已熄火」；再次建立 Session 成功，畫面回到啟動前檢查中。",
    },
    {
        "key": "srdt_timeout",
        "title": "9. SRDT 逾時自動熄火（TIMEOUT）→ 緊急熄火",
        "steps": [
            ("create", "建立 Session"),
            ("mqtt", "PRECHECK_OK", "A. 前置檢查通過"),
            ("mqtt", "ACC_IGN_ON", "B. ACC 已 ON"),
            ("mqtt", "TBOX_GATE2", "Gate2. TBOX 開機回報"),
            ("mqtt", "SHUTDOWN_TIMEOUT", "D-異. SRDT 逾時熄火"),
            ("wait", 3, "觀察狀態"),
            ("mqtt", "TBOX_ENGINE_OFF", "E. TBOX 熄火確認"),
        ],
        "expect": "發生異常，緊急熄火（紅）；此情況目前沒有失敗原因文案（failure_reason 為空，failure_code 為 ACC_ENG_OFF_BY_TIMEOUT）；頂欄「熄火中」、不可重啟；送 E 之後可重啟。",
    },
    {
        "key": "engine_off_unknown",
        "title": "10. 熄火狀態未知：3 分鐘沒收到 TBOX 熄火確認 → 之後補回（約 4 分鐘）",
        "steps": [
            ("create", "建立 Session"),
            ("mqtt", "PRECHECK_OK", "A. 前置檢查通過"),
            ("mqtt", "ACC_IGN_ON", "B. ACC 已 ON"),
            ("mqtt", "TBOX_GATE2", "Gate2. TBOX 開機回報"),
            ("mqtt", "ENG_START", "C. 引擎已點火"),
            ("mqtt", "TBOX_ENGINE_CONFIRM", "C+. TBOX 車況確認（3 分鐘計時從這裡起算）"),
            ("mqtt", "SHUTDOWN_CMD", "D. 正常熄火（SRDT 回報）"),
            ("wait", ENGINE_OFF_UNKNOWN_WAIT_SECONDS, "等待 gateway 的熄火確認逾時（頂欄應變「熄火狀態未知」）"),
            ("mqtt", "TBOX_ENGINE_OFF", "E. TBOX 遲到的熄火確認"),
        ],
        "expect": "送 D 之後頂欄「熄火中」、引擎磚「啟動中」；約 3 分鐘後頂欄與引擎磚都變「熄火狀態未知」，session 結束、可否重啟＝可；最後送 E 之後變回「已熄火」。3 分鐘內送 E 則不會出現「熄火狀態未知」（情境 1 即是）。",
    },
    {
        "key": "srdt_no_response",
        "title": "11. SRDT 無回應：4 分鐘沒有任何回報 → 啟動失敗（約 4 分鐘）",
        "steps": [
            ("create", "建立 Session"),
            ("wait", SRDT_NO_RESPONSE_WAIT_SECONDS, "不送任何封包，等待 gateway 的 SRDT 無回應逾時"),
        ],
        "expect": "建立後維持「啟動前檢查中」約 4 分鐘；逾時後變啟動失敗（紅），失敗原因：遠端啟動設備無回應（車輛電瓶可能為低電壓狀態）；頂欄「已熄火」、可否重啟＝可（車輛從未通電）。",
    },
]


def scenario_has_mqtt(scenario):
    return any(step[0] == "mqtt" for step in scenario["steps"])


class ScrollableFrame(ttk.Frame):
    """可垂直捲動的容器。子元件請放進 self.inner。

    - 視窗夠高時：inner 會被撐到跟可視區一樣高，裡面 expand=True 的元件照常延展。
    - 視窗不夠高時：inner 維持自身需要的高度，右側出現捲軸，可用滑鼠滾輪捲動。
    - 滑鼠停在 Text / ScrolledText 上時，滾輪交給該文字框自己捲動。
    """

    def __init__(self, parent, **kwargs):
        super().__init__(parent, **kwargs)
        self.canvas = tk.Canvas(self, highlightthickness=0, borderwidth=0)
        self.vbar = ttk.Scrollbar(self, orient=tk.VERTICAL, command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.vbar.set)

        self.inner = ttk.Frame(self.canvas)
        self._win = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")

        self.canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self._vbar_visible = False

        self.inner.bind("<Configure>", lambda e: self._relayout())
        self.canvas.bind("<Configure>", lambda e: self._relayout())

        # 只在滑鼠進入此區域時接管滾輪
        self.bind("<Enter>", lambda e: self._bind_wheel())
        self.bind("<Leave>", lambda e: self._unbind_wheel())

    def _relayout(self):
        cw = self.canvas.winfo_width()
        ch = self.canvas.winfo_height()
        need_h = self.inner.winfo_reqheight()
        self.canvas.itemconfigure(self._win, width=cw, height=max(ch, need_h))
        self.canvas.configure(scrollregion=(0, 0, cw, max(ch, need_h)))

        need_bar = need_h > ch > 1
        if need_bar and not self._vbar_visible:
            self.vbar.pack(side=tk.RIGHT, fill=tk.Y, before=self.canvas)
            self._vbar_visible = True
        elif not need_bar and self._vbar_visible:
            self.vbar.pack_forget()
            self._vbar_visible = False
            self.canvas.yview_moveto(0)

    def _bind_wheel(self):
        self.bind_all("<MouseWheel>", self._on_wheel)       # Windows / macOS
        self.bind_all("<Button-4>", self._on_wheel)         # Linux 上滾
        self.bind_all("<Button-5>", self._on_wheel)         # Linux 下滾

    def _unbind_wheel(self):
        self.unbind_all("<MouseWheel>")
        self.unbind_all("<Button-4>")
        self.unbind_all("<Button-5>")

    def _on_wheel(self, event):
        if not self._vbar_visible:
            return
        # 文字框自己有捲軸，讓它自己處理
        if isinstance(event.widget, tk.Text):
            return
        if getattr(event, "num", None) == 4:
            step = -1
        elif getattr(event, "num", None) == 5:
            step = 1
        elif sys.platform == "darwin":
            step = -event.delta
        else:
            step = -int(event.delta / 120) or (-1 if event.delta > 0 else 1)
        self.canvas.yview_scroll(step, "units")


class FmsTesterApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f"FMS 車機模擬器 & 狀態視覺化工具_{VERSION}")
        self._fit_window_to_screen(1280, 820)

        # MQTT / WS 連線狀態
        self.mqtt_client = None
        self.mqtt_connected = False
        self.mqtt_auth_fail_count = 0
        self.last_connect_ts = None
        self.ws_app = None
        self.ws_connected = False
        self.subscribed_device_id = None
        self.last_device_ts = None

        # Session 狀態（建立 Session 後填入）
        self.access_token = None         # fms3_api 登入取得的 accessToken（只放記憶體，不寫檔、不進日誌）
        self.current_session_id = None   # sessionId（ULID）
        self.auto_play_running = False   # 情境播放是否進行中
        self._scenario_pin = None        # 情境播放時鎖定的 (sid, SRDT IMEI, TBOX IMEI)，避免手動操作污染
        self._stop_play = False          # 要求停止情境播放
        self.last_unified = None         # 最近一次收到的 unified 狀態（供複製）

        self._init_ui()

        if _EXTERNAL_CONFIG:
            self.log("CONFIG", f"已從設定檔載入連線資訊: {CONFIG_PATH}")
        else:
            self.log("CONFIG", f"找不到設定檔 ({CONFIG_PATH})，請手動輸入連線資訊")

        self._apply_mode()
        self._load_flow_preset("PRECHECK_OK")
        self._on_scenario_selected()
        self._tick_freshness()

    # =========================================================================
    # UI 初始化
    # =========================================================================

    def _fit_window_to_screen(self, want_w, want_h):
        """依螢幕可用大小決定視窗尺寸，避免在小螢幕 / Windows 125%~150% 縮放下超出畫面。"""
        self.update_idletasks()
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        # 預留工作列 / Dock / 標題列的空間
        w = min(want_w, sw - 40)
        h = min(want_h, sh - 100)
        x = max((sw - w) // 2, 0)
        y = max((sh - h) // 2 - 20, 0)
        self.geometry(f"{w}x{h}+{x}+{y}")
        self.minsize(min(800, w), min(480, h))

    def _init_ui(self):
        style = ttk.Style()
        style.theme_use("clam")

        main_pane = ttk.PanedWindow(self, orient=tk.HORIZONTAL)
        main_pane.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)

        # 左側內容最多，改成可捲動容器：空間夠時跟原本一樣撐滿，不夠時出現捲軸
        left_scroll = ScrollableFrame(main_pane)
        right_frame = ttk.Frame(main_pane)
        main_pane.add(left_scroll, weight=3)
        main_pane.add(right_frame, weight=2)

        self._build_left(left_scroll.inner)
        self._build_right(right_frame)

        # 視窗顯示後，依左欄內容需要的寬度設定分隔線位置（右欄至少保留 420px）
        def _place_sash():
            total = main_pane.winfo_width()
            if total <= 1:
                self.after(50, _place_sash)
                return
            need = left_scroll.inner.winfo_reqwidth() + 20  # 20 = 捲軸寬度
            main_pane.sashpos(0, max(300, min(need, total - 420)))
        self.after(50, _place_sash)

    def _build_left(self, parent):
        # ── 1. 連線設定 ──────────────────────────────────────────────────────
        conn_group = ttk.LabelFrame(parent, text=" 1. 連線設定 ", padding=10)
        conn_group.pack(fill=tk.X, pady=(0, 8))

        g = {'padx': 5, 'pady': 3, 'sticky': tk.W}

        ttk.Label(conn_group, text="MQTT Host:").grid(row=0, column=0, **g)
        self.entry_mqtt_host = ttk.Entry(conn_group, width=26)
        self.entry_mqtt_host.insert(0, DEFAULT_MQTT_HOST)
        self.entry_mqtt_host.grid(row=0, column=1, **g)

        ttk.Label(conn_group, text="Port:").grid(row=0, column=2, **g)
        self.entry_mqtt_port = ttk.Entry(conn_group, width=7)
        self.entry_mqtt_port.insert(0, str(DEFAULT_MQTT_PORT))
        self.entry_mqtt_port.grid(row=0, column=3, **g)

        ttk.Label(conn_group, text="User:").grid(row=1, column=0, **g)
        self.entry_mqtt_user = ttk.Entry(conn_group, width=26)
        self.entry_mqtt_user.insert(0, DEFAULT_MQTT_USER)
        self.entry_mqtt_user.grid(row=1, column=1, **g)

        ttk.Label(conn_group, text="Password:").grid(row=1, column=2, **g)
        self.entry_mqtt_pass = ttk.Entry(conn_group, width=12, show="*")
        self.entry_mqtt_pass.insert(0, DEFAULT_MQTT_PASS)
        self.entry_mqtt_pass.grid(row=1, column=3, **g)

        ttk.Label(conn_group, text="WS Gateway:").grid(row=2, column=0, **g)
        self.entry_ws_url = ttk.Entry(conn_group, width=26)
        self.entry_ws_url.insert(0, DEFAULT_WS_URL)
        self.entry_ws_url.grid(row=2, column=1, **g)

        ttk.Label(conn_group, text="SRDT IMEI:").grid(row=2, column=2, **g)
        self.entry_device_id = ttk.Entry(conn_group, width=16)
        self.entry_device_id.insert(0, DEFAULT_DEVICE_ID)
        self.entry_device_id.grid(row=2, column=3, **g)

        ttk.Label(conn_group, text="API Base URL:").grid(row=3, column=0, **g)
        self.entry_api_base_url = ttk.Entry(conn_group, width=26)
        self.entry_api_base_url.insert(0, DEFAULT_API_BASE_URL)
        self.entry_api_base_url.grid(row=3, column=1, **g)

        ttk.Label(conn_group, text="Topic 樣板:").grid(row=3, column=2, **g)
        self.entry_topic_template = ttk.Entry(conn_group, width=26)
        self.entry_topic_template.insert(0, DEFAULT_TOPIC_TEMPLATE)
        self.entry_topic_template.grid(row=3, column=3, sticky=tk.EW, padx=5, pady=3)

        # 按鈕列
        btn_row = ttk.Frame(conn_group)
        btn_row.grid(row=4, column=0, columnspan=4, sticky=tk.EW, pady=(8, 0))
        for i in range(4):
            btn_row.columnconfigure(i, weight=1)

        self.btn_connect_mqtt = ttk.Button(btn_row, text="🔌 連線 MQTT", command=self._connect_mqtt_thread)
        self.btn_connect_mqtt.grid(row=0, column=0, padx=3, sticky=tk.EW)

        self.btn_connect_ws = ttk.Button(btn_row, text="🔌 連線 WebSocket", command=self._connect_ws_thread)
        self.btn_connect_ws.grid(row=0, column=1, padx=3, sticky=tk.EW)

        self.btn_switch_device = ttk.Button(btn_row, text="🔄 訂閱（依目前模式）", command=self._switch_device)
        self.btn_switch_device.grid(row=0, column=2, padx=3, sticky=tk.EW)

        self.btn_reset_all = ttk.Button(btn_row, text="♻️ 全部重置", command=self._reset_all)
        self.btn_reset_all.grid(row=0, column=3, padx=3, sticky=tk.EW)

        ttk.Label(
            conn_group,
            text="※ MQTT / WebSocket / API 三個連線各自獨立，可按需求只連其中一個",
            font=("Helvetica", 8), foreground="#718096",
        ).grid(row=5, column=0, columnspan=4, sticky=tk.W, pady=(4, 0))

        # ── 1b. 操作模式與 fms3_api 設定 ────────────────────────────────────────
        mode_group = ttk.LabelFrame(parent, text=" 1b. 操作模式（建立 Session 的路徑）", padding=10)
        mode_group.pack(fill=tk.X, pady=(0, 8))
        mode_group.columnconfigure(1, weight=1)
        mode_group.columnconfigure(3, weight=1)
        m = {'padx': 4, 'pady': 2, 'sticky': tk.W}

        self.combo_mode = ttk.Combobox(mode_group, state="readonly", values=[MODE_GATEWAY, MODE_FMS3])
        self.combo_mode.current(0)
        self.combo_mode.grid(row=0, column=0, columnspan=4, sticky=tk.EW, padx=4, pady=(0, 4))
        self.combo_mode.bind("<<ComboboxSelected>>", lambda e: self._apply_mode())

        ttk.Label(mode_group, text="fms3_api URL:").grid(row=1, column=0, **m)
        self.entry_fms3_url = ttk.Entry(mode_group)
        self.entry_fms3_url.insert(0, DEFAULT_FMS3_API_URL)
        self.entry_fms3_url.grid(row=1, column=1, columnspan=3, sticky=tk.EW, padx=4, pady=2)

        ttk.Label(mode_group, text="x-api-key:").grid(row=2, column=0, **m)
        self.entry_api_key = ttk.Entry(mode_group, show="*")
        self.entry_api_key.insert(0, DEFAULT_API_KEY)
        self.entry_api_key.grid(row=2, column=1, sticky=tk.EW, padx=4, pady=2)

        ttk.Label(mode_group, text="登入帳號:").grid(row=2, column=2, **m)
        self.entry_login_name = ttk.Entry(mode_group)
        self.entry_login_name.insert(0, DEFAULT_LOGIN_NAME)
        self.entry_login_name.grid(row=2, column=3, sticky=tk.EW, padx=4, pady=2)

        ttk.Label(mode_group, text="登入密碼:").grid(row=3, column=0, **m)
        self.entry_login_pass = ttk.Entry(mode_group, show="*")
        self.entry_login_pass.grid(row=3, column=1, sticky=tk.EW, padx=4, pady=2)

        self.btn_login = ttk.Button(mode_group, text="🔑 登入取得 accessToken", command=self._login_thread)
        self.btn_login.grid(row=3, column=2, columnspan=2, sticky=tk.EW, padx=4, pady=2)

        self.lbl_login_state = ttk.Label(mode_group, text="尚未登入", font=("Helvetica", 8), foreground="#718096")
        self.lbl_login_state.grid(row=4, column=0, columnspan=4, sticky=tk.W, padx=4)

        self.lbl_mode_hint = ttk.Label(mode_group, text="", font=("Helvetica", 8), foreground="#2B6CB0",
                                       wraplength=600, justify=tk.LEFT)
        self.lbl_mode_hint.grid(row=5, column=0, columnspan=4, sticky=tk.W, padx=4, pady=(4, 0))

        # ── 2. Session 管理 ───────────────────────────────────────────────────
        session_group = ttk.LabelFrame(parent, text=" 2. Session 管理（遠端啟動流程起點）", padding=10)
        session_group.pack(fill=tk.X, pady=(0, 8))

        # 操作者資訊（選填，建立 Session 時一併帶給 gateway，會出現在 unified 的 operator_name / car_no）
        op_row = ttk.Frame(session_group)
        op_row.pack(fill=tk.X, pady=(0, 6))
        for i in (1, 3):
            op_row.columnconfigure(i, weight=1)
        o = {'padx': 4, 'pady': 2, 'sticky': tk.W}

        ttk.Label(op_row, text="操作者 ID:").grid(row=0, column=0, **o)
        self.entry_operator_id = ttk.Entry(op_row, width=16)
        self.entry_operator_id.insert(0, DEFAULT_OPERATOR_ID)
        self.entry_operator_id.grid(row=0, column=1, sticky=tk.EW, padx=4, pady=2)

        ttk.Label(op_row, text="操作者姓名:").grid(row=0, column=2, **o)
        self.entry_operator_name = ttk.Entry(op_row, width=16)
        self.entry_operator_name.insert(0, DEFAULT_OPERATOR_NAME)
        self.entry_operator_name.grid(row=0, column=3, sticky=tk.EW, padx=4, pady=2)

        ttk.Label(op_row, text="車牌:").grid(row=1, column=0, **o)
        self.entry_car_no = ttk.Entry(op_row, width=16)
        self.entry_car_no.insert(0, DEFAULT_CAR_NO)
        self.entry_car_no.grid(row=1, column=1, sticky=tk.EW, padx=4, pady=2)

        self.lbl_tbox = ttk.Label(op_row, text="TBOX IMEI(選填):")
        self.lbl_tbox.grid(row=1, column=2, **o)
        self.entry_tbox_imei = ttk.Entry(op_row, width=16)
        self.entry_tbox_imei.grid(row=1, column=3, sticky=tk.EW, padx=4, pady=2)

        session_top = ttk.Frame(session_group)
        session_top.pack(fill=tk.X)
        session_top.columnconfigure(1, weight=1)

        ttk.Label(session_top, text="目前 Session ID:").grid(row=0, column=0, padx=(0, 8), sticky=tk.W)
        self.entry_session_id = ttk.Entry(session_top)
        self.entry_session_id.grid(row=0, column=1, sticky=tk.EW)

        btn_session_row = ttk.Frame(session_group)
        btn_session_row.pack(fill=tk.X, pady=(8, 0))
        for i in range(4):
            btn_session_row.columnconfigure(i, weight=1)

        self.btn_create_session = ttk.Button(
            btn_session_row, text="🚗 建立 Session（按下啟動）",
            command=self._create_session_thread
        )
        self.btn_create_session.grid(row=0, column=0, padx=(0, 4), sticky=tk.EW)

        self.btn_release = ttk.Button(
            btn_session_row, text="🛠 人工排除（確認已熄火）",
            command=self._release_thread
        )
        self.btn_release.grid(row=0, column=1, padx=4, sticky=tk.EW)

        self.btn_clear_session = ttk.Button(
            btn_session_row, text="🗑 清除 Session ID",
            command=self._clear_session
        )
        self.btn_clear_session.grid(row=0, column=2, padx=4, sticky=tk.EW)

        self.btn_query_status = ttk.Button(
            btn_session_row, text="🔍 查詢 status",
            command=self._query_status_thread
        )
        self.btn_query_status.grid(row=0, column=3, padx=(4, 0), sticky=tk.EW)

        ttk.Label(
            session_group,
            text="※ 操作者與車牌為選填；建立 Session 後，sid 會自動帶入下方所有 Inform 封包。\n"
                 "※ 人工排除：前一筆已結束但 TBOX 沒回報熄火，營運人員確認車輛已熄火後使用。",
            font=("Helvetica", 8), foreground="#718096", justify=tk.LEFT,
        ).pack(fill=tk.X, pady=(6, 0))

        # ── 3. 情境播放 ──────────────────────────────────────────────────────
        scen_group = ttk.LabelFrame(parent, text=" 3. 情境播放（一鍵走完整段流程）", padding=10)
        scen_group.pack(fill=tk.X, pady=(0, 8))
        scen_group.columnconfigure(0, weight=1)

        self.combo_scenario = ttk.Combobox(
            scen_group, state="readonly",
            values=[s["title"] for s in SCENARIOS],
        )
        self.combo_scenario.current(0)
        self.combo_scenario.grid(row=0, column=0, columnspan=2, sticky=tk.EW)
        self.combo_scenario.bind("<<ComboboxSelected>>", lambda e: self._on_scenario_selected())
        # 避免滑鼠滾輪滾過下拉選單時悄悄換掉情境（曾造成誤播放成別的情境）
        for _seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.combo_scenario.bind(_seq, lambda e: "break")

        self.btn_play = ttk.Button(scen_group, text="▶ 播放情境", command=self._play_scenario_thread)
        self.btn_play.grid(row=1, column=0, sticky=tk.EW, pady=(6, 0), padx=(0, 4))
        self.btn_stop = ttk.Button(scen_group, text="⏹ 停止", command=self._stop_scenario)
        self.btn_stop.grid(row=1, column=1, sticky=tk.EW, pady=(6, 0), padx=(4, 0))
        scen_group.columnconfigure(1, weight=1)

        self.lbl_scenario_steps = ttk.Label(
            scen_group, text="", font=("Helvetica", 8), foreground="#4A5568", wraplength=620, justify=tk.LEFT,
        )
        self.lbl_scenario_steps.grid(row=2, column=0, columnspan=2, sticky=tk.W, pady=(6, 0))

        self.lbl_scenario_expect = ttk.Label(
            scen_group, text="", font=("Helvetica", 9), foreground="#2B6CB0", wraplength=620, justify=tk.LEFT,
        )
        self.lbl_scenario_expect.grid(row=3, column=0, columnspan=2, sticky=tk.W, pady=(4, 0))

        self.lbl_auto_status = ttk.Label(scen_group, text="", foreground="#718096", font=("Helvetica", 8))
        self.lbl_auto_status.grid(row=4, column=0, columnspan=2, sticky=tk.W, pady=(4, 0))

        # ── 4. 手動流程步驟 Preset ───────────────────────────────────────────
        flow_group = ttk.LabelFrame(parent, text=" 4. 手動送單一步驟（對齊 V0.0.0.6）", padding=10)
        flow_group.pack(fill=tk.X, pady=(0, 8))

        ttk.Label(
            flow_group,
            text="步驟按鈕會將對應的 Inform 封包填入下方編輯器；填入後按「🚀 發送」手動發送。",
            font=("Helvetica", 8), foreground="#718096", wraplength=600,
        ).grid(row=0, column=0, columnspan=4, sticky=tk.W, pady=(0, 6))

        b = {'padx': 3, 'pady': 3, 'sticky': tk.EW}

        ttk.Label(flow_group, text="正常流程:", font=("Helvetica", 8, "bold")).grid(row=1, column=0, sticky=tk.W, padx=(0, 3))
        ttk.Button(flow_group, text="A. 前置檢查通過 ✅",
                   command=lambda: self._load_flow_preset("PRECHECK_OK")).grid(row=1, column=1, **b)
        ttk.Button(flow_group, text="B. ACC 已 ON ✅",
                   command=lambda: self._load_flow_preset("ACC_IGN_ON")).grid(row=1, column=2, **b)
        ttk.Button(flow_group, text="Gate2. TBOX 開機回報",
                   command=lambda: self._load_flow_preset("TBOX_GATE2")).grid(row=1, column=3, **b)

        ttk.Button(flow_group, text="C. 引擎已點火 ✅",
                   command=lambda: self._load_flow_preset("ENG_START")).grid(row=2, column=1, **b)
        ttk.Button(flow_group, text="C+. TBOX 車況確認 (RPM 800)",
                   command=lambda: self._load_flow_preset("TBOX_ENGINE_CONFIRM")).grid(row=2, column=2, **b)
        ttk.Button(flow_group, text="D. 正常熄火 ✅",
                   command=lambda: self._load_flow_preset("SHUTDOWN_CMD")).grid(row=2, column=3, **b)

        ttk.Label(flow_group, text="異常情境:", font=("Helvetica", 8, "bold")).grid(row=3, column=0, sticky=tk.W, padx=(0, 3), pady=(6, 0))
        ttk.Button(flow_group, text="A-失. 車門未關 ❌",
                   command=lambda: self._load_flow_preset("PRECHECK_FAIL_DOOR")).grid(row=3, column=1, **b)
        ttk.Button(flow_group, text="A-失. 鑰匙插入 ❌",
                   command=lambda: self._load_flow_preset("PRECHECK_FAIL_KEY")).grid(row=3, column=2, **b)
        ttk.Button(flow_group, text="B-失. 解鎖失敗 ❌",
                   command=lambda: self._load_flow_preset("ACC_FAIL_DEALARM")).grid(row=3, column=3, **b)

        ttk.Button(flow_group, text="C-失. 引擎啟動失敗(門開) ❌",
                   command=lambda: self._load_flow_preset("ENG_FAIL_DOOR")).grid(row=4, column=1, **b)
        ttk.Button(flow_group, text="Gate2-失. TBOX 低電壓 ❌",
                   command=lambda: self._load_flow_preset("TBOX_LOW_BATTERY")).grid(row=4, column=2, **b)
        ttk.Button(flow_group, text="D-異. 逾時熄火 ❌",
                   command=lambda: self._load_flow_preset("SHUTDOWN_TIMEOUT")).grid(row=4, column=3, **b)

        ttk.Label(flow_group, text="熄火確認:", font=("Helvetica", 8, "bold")).grid(row=5, column=0, sticky=tk.W, padx=(0, 3), pady=(6, 0))
        ttk.Button(flow_group, text="E. TBOX 熄火確認 ✅（can_restart → true）",
                   command=lambda: self._load_flow_preset("TBOX_ENGINE_OFF")).grid(row=5, column=1, columnspan=2, **b)

        for i in range(1, 4):
            flow_group.columnconfigure(i, weight=1)

        # ── 5. MQTT Payload 編輯器 ────────────────────────────────────────────
        payload_group = ttk.LabelFrame(parent, text=" 5. MQTT Inform Payload 編輯器 ", padding=10)
        payload_group.pack(fill=tk.BOTH, expand=True)

        # 先把按鈕釘在底部再放編輯器：空間不足時被壓縮的是編輯器，而不是按鈕
        self.btn_send = ttk.Button(payload_group, text="🚀 發送 MQTT Inform 封包", command=self._publish_mqtt)
        self.btn_send.pack(side=tk.BOTTOM, fill=tk.X)

        self.txt_payload = scrolledtext.ScrolledText(payload_group, height=8, font=("Consolas", 10))
        self.txt_payload.pack(side=tk.TOP, fill=tk.BOTH, expand=True, pady=(0, 5))

    def _build_right(self, parent):
        # ── 實時車輛狀態 ──────────────────────────────────────────────────────
        status_group = ttk.LabelFrame(parent, text=" 實時車輛狀態 (WebSocket) ", padding=10)
        status_group.pack(fill=tk.X, pady=(0, 8))

        self.lbl_ui_state = tk.Label(
            status_group, text="等待數據中...",
            font=("Helvetica", 14, "bold"), bg="#4A5568", fg="white", pady=8
        )
        self.lbl_ui_state.pack(fill=tk.X, pady=(0, 4))

        # 車輛列表頂端的簡短文字（display_bar_text）
        self.lbl_bar_text = tk.Label(
            status_group, text="Top bar：—",
            font=("Helvetica", 10, "bold"), bg="#EDF2F7", fg="#2D3748", pady=4, anchor="w", padx=8
        )
        self.lbl_bar_text.pack(fill=tk.X, pady=(0, 4))

        self.lbl_freshness = tk.Label(
            status_group, text="尚未收到資料",
            font=("Helvetica", 8), fg="#718096", anchor="w"
        )
        self.lbl_freshness.pack(fill=tk.X, pady=(0, 6))

        cards_frame = ttk.Frame(status_group)
        cards_frame.pack(fill=tk.X)

        self.lbl_door_lock   = self._create_card(cards_frame, "門鎖狀態",    "未知",  0, 0)
        self.lbl_door_open   = self._create_card(cards_frame, "車門狀況",    "未知",  0, 1)
        self.lbl_engine      = self._create_card(cards_frame, "引擎狀態",    "熄火 (OFF)", 0, 2)
        self.lbl_battery     = self._create_card(cards_frame, "電瓶電壓",    "0 V",   0, 3)
        self.lbl_mileage     = self._create_card(cards_frame, "里程",        "0 km",  1, 0)
        self.lbl_fuel_level  = self._create_card(cards_frame, "油量",        "0 %",   1, 1)
        self.lbl_can_restart = self._create_card(cards_frame, "可否重啟",    "未知",  1, 2)
        self.lbl_retry_count = self._create_card(cards_frame, "點火嘗試次數","0",     1, 3)

        # 五項檢查燈號
        checks_row = ttk.Frame(status_group)
        checks_row.pack(fill=tk.X, pady=(6, 0))
        ttk.Label(checks_row, text="啟動前檢查：", font=("Helvetica", 8)).pack(side=tk.LEFT, padx=(0, 4))
        self.check_labels = {}
        for key, text in CHECK_LABELS:
            lbl = tk.Label(checks_row, text=text, bg=CHECK_COLORS["UNKNOWN"], fg="white",
                           font=("Helvetica", 9, "bold"), padx=6, pady=2)
            lbl.pack(side=tk.LEFT, padx=2)
            self.check_labels[key] = lbl

        ttk.Label(
            status_group,
            text="※ 灰=尚未取得、綠=通過、紅=未通過；可否重啟／點火嘗試次數僅在有進行中 Session 時才會變化",
            font=("Helvetica", 8), foreground="#718096",
        ).pack(fill=tk.X, pady=(4, 0))

        self.lbl_session_info = tk.Label(
            status_group, text="Session：—", font=("Helvetica", 8), fg="#4A5568", anchor="w", justify=tk.LEFT,
            wraplength=480,
        )
        self.lbl_session_info.pack(fill=tk.X, pady=(4, 0))

        self.lbl_dtc = tk.Label(status_group, text="DTC 錯誤碼: 無", font=("Helvetica", 9), fg="#4A5568", anchor="w")
        self.lbl_dtc.pack(fill=tk.X, pady=(3, 0))

        self.lbl_failure_reason = tk.Label(status_group, text="", font=("Helvetica", 9), fg="#E53E3E", anchor="w",
                                           wraplength=480, justify=tk.LEFT)
        self.lbl_failure_reason.pack(fill=tk.X, pady=(2, 0))

        # ── 連線狀態指示燈 ───────────────────────────────────────────────────
        conn_status_frame = ttk.Frame(parent)
        conn_status_frame.pack(fill=tk.X, pady=(0, 8))

        self.lbl_status_mqtt = tk.Label(
            conn_status_frame, text="MQTT: 未連線",
            bg="#E53E3E", fg="white", font=("Helvetica", 9, "bold"), width=15
        )
        self.lbl_status_mqtt.pack(side=tk.LEFT, padx=(0, 5))

        self.lbl_status_ws = tk.Label(
            conn_status_frame, text="WebSocket: 未連線",
            bg="#E53E3E", fg="white", font=("Helvetica", 9, "bold"), width=20
        )
        self.lbl_status_ws.pack(side=tk.LEFT)

        # ── 日誌 / unified JSON 分頁 ─────────────────────────────────────────
        notebook = ttk.Notebook(parent)
        notebook.pack(fill=tk.BOTH, expand=True)

        log_tab = ttk.Frame(notebook, padding=6)
        json_tab = ttk.Frame(notebook, padding=6)
        notebook.add(log_tab, text="系統日誌")
        notebook.add(json_tab, text="unified JSON（前端對欄位用）")

        self.txt_log = scrolledtext.ScrolledText(log_tab, height=10, font=("Consolas", 9), state="disabled")
        self.txt_log.pack(fill=tk.BOTH, expand=True)

        json_btn_row = ttk.Frame(json_tab)
        json_btn_row.pack(side=tk.BOTTOM, fill=tk.X, pady=(4, 0))
        ttk.Button(json_btn_row, text="📋 複製 JSON", command=self._copy_unified_json).pack(side=tk.LEFT)
        self.lbl_json_hint = ttk.Label(json_btn_row, text="", font=("Helvetica", 8), foreground="#718096")
        self.lbl_json_hint.pack(side=tk.LEFT, padx=8)

        self.txt_json = scrolledtext.ScrolledText(json_tab, height=10, font=("Consolas", 9), state="disabled")
        self.txt_json.pack(side=tk.TOP, fill=tk.BOTH, expand=True)

    # =========================================================================
    # HTTP 輔助
    # =========================================================================

    def _http_post(self, url, body, headers=None):
        """發 POST。回傳 (http_status, parsed_json_or_None, raw_text)。
        網路層例外（連不上、逾時）直接往外丟，由呼叫端處理。header 內容（含 token）不會被記錄。"""
        hdrs = {"Content-Type": "application/json", "Accept": "application/json"}
        if headers:
            hdrs.update(headers)
        req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers=hdrs, method="POST")
        # 測試環境不需要嚴格的 SSL 驗證
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE

        try:
            with urllib.request.urlopen(req, context=ctx, timeout=10) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                return resp.status, self._parse_json(raw), raw
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", errors="replace")
            return e.code, self._parse_json(raw), raw

    def _api_post(self, path, body):
        """對 gateway 發 POST（直連模式與人工排除使用）。"""
        api_base = self.entry_api_base_url.get().strip().rstrip("/")
        return self._http_post(f"{api_base}{path}", body)

    def _fms3_headers(self):
        headers = {}
        key = self.entry_api_key.get().strip()
        if key:
            headers["x-api-key"] = key
        if self.access_token:
            headers["Authorization"] = f"Bearer {self.access_token}"
        return headers

    def _fms3_post(self, path, body, with_token=True):
        base = self.entry_fms3_url.get().strip().rstrip("/")
        headers = self._fms3_headers()
        if not with_token:
            headers.pop("Authorization", None)
        return self._http_post(f"{base}{path}", body, headers)

    def _blocked_reason(self, *imeis):
        """若任一 IMEI 屬於不可使用的設備（韌體組測試配對），回傳說明；否則回傳 None。"""
        for imei in imeis:
            if imei and str(imei).strip() in BLOCKED_IMEIS:
                return f"{imei}（{BLOCKED_IMEIS[str(imei).strip()]}）"
        return None

    def _is_fms3(self):
        return self.combo_mode.get() == MODE_FMS3

    @staticmethod
    def _fms3_status(parsed):
        """fms3_api 的回應以 status 表示結果，0 為成功。回傳字串，取不到回傳 None。"""
        if not parsed or "status" not in parsed:
            return None
        return str(parsed.get("status"))

    @staticmethod
    def _fms3_error_text(parsed, raw, http_status):
        code = None
        msg = None
        if parsed:
            code = str(parsed["status"]) if "status" in parsed else None
            msg = parsed.get("message")
        if http_status == 401:
            return code, "HTTP 401：x-api-key 或 accessToken 無效／已過期，請重新登入"
        hint = FMS3_ERROR_HINTS.get(code or "", "")
        text = f"HTTP {http_status} / status={code} / {msg or raw[:200]}"
        if hint:
            text += f"  → {hint}"
        return code, text

    @staticmethod
    def _parse_json(raw):
        try:
            value = json.loads(raw)
            return value if isinstance(value, dict) else None
        except Exception:
            return None

    @staticmethod
    def _error_text(parsed, raw, http_status):
        """從 gateway 的錯誤回應取出 (returnCode, 說明文字)。"""
        code = None
        msg = None
        if parsed:
            code = parsed.get("returnCode")
            msg = parsed.get("returnMsg") or parsed.get("message")
        code = str(code) if code is not None else None
        if not msg:
            msg = raw[:200]
        hint = ERROR_HINTS.get(code or "", "")
        text = f"HTTP {http_status} / returnCode={code} / {msg}"
        if hint:
            text += f"  → {hint}"
        return code, text

    # =========================================================================
    # Session 管理
    # =========================================================================

    def _create_session_thread(self):
        if self.auto_play_running:
            if not messagebox.askyesno(
                "情境播放中",
                "目前有情境正在播放。\n手動建立新 Session 會讓畫面與日誌混在一起，"
                "也可能因為舊 Session 尚未結束而被擋。\n\n建議先等播放完成或按「停止」。仍要建立嗎？",
            ):
                return
            self.log("WARN", "情境播放中手動建立 Session（情境已鎖定自己的 Session，不受影響）")
        self.btn_create_session.config(state="disabled", text="建立中...")

        def _run():
            try:
                self._do_create_session()
            finally:
                self._set_widget(self.btn_create_session, state="normal", text="🚗 建立 Session（按下啟動）")
        threading.Thread(target=_run, daemon=True).start()

    def _build_create_body(self, device_id):
        body = {"imei": device_id, "command": "REMOTE_CHECK_CAR_STATUS"}
        op_id = self.entry_operator_id.get().strip()
        op_name = self.entry_operator_name.get().strip()
        car_no = self.entry_car_no.get().strip()
        tbox = self.entry_tbox_imei.get().strip()
        if op_id:
            body["operatorId"] = op_id
        if op_name:
            body["operatorName"] = op_name
        if car_no:
            body["carNo"] = car_no
        if tbox:
            body["tboxImei"] = tbox
        return body

    def _do_create_session(self, expect=None):
        """建立 Session。回傳 True 表示「結果符合預期」：
        - expect 為 None：成功建立才是 True。
        - expect 為 returnCode 字串：被 gateway 以該代碼拒絕才是 True（用於展示被擋的情境）。"""
        if self._is_fms3():
            return self._do_create_session_fms3(expect)

        device_id = self.entry_device_id.get().strip() or DEFAULT_DEVICE_ID
        tbox = self.entry_tbox_imei.get().strip()
        blocked = self._blocked_reason(device_id, tbox)
        if blocked:
            self.log("ERROR", f"⛔ 已阻擋：{blocked} 是韌體組正在使用的設備，禁止發送。請改用假配對")
            return False
        if not (device_id.isdigit() and len(device_id) == 15):
            self.log("ERROR", "SRDT IMEI 必須為 15 碼數字")
            return False
        if tbox and not (tbox.isdigit() and len(tbox) == 15):
            self.log("ERROR", "TBOX IMEI 必須為 15 碼數字（不需要時請留空）")
            return False

        body = self._build_create_body(device_id)
        extras = [k for k in ("operatorId", "operatorName", "carNo", "tboxImei") if k in body]
        self.log("API", f"建立 Session：imei={device_id}，附帶欄位={extras or '無'}")

        try:
            status, parsed, raw = self._api_post("/device-command/remote-start", body)
        except Exception as e:
            self.log("ERROR", f"建立 Session 例外: {e}")
            return False

        data = (parsed or {}).get("data") or {}
        session_id = data.get("sessionId") if isinstance(data, dict) else None
        if session_id:
            if expect:
                self.log("ERROR", f"預期被 gateway 拒絕（{expect}），但實際建立成功：{session_id}")
                self.current_session_id = session_id
                self.after(0, self._update_session_label, session_id)
                return False
            self.current_session_id = session_id
            self.log("SESSION", f"✅ Session 建立成功！sessionId={session_id}  state={data.get('state', '')}")
            self.after(0, self._update_session_label, session_id)
            return True

        code, text = self._error_text(parsed, raw, status)
        if expect and code == str(expect):
            self.log("SESSION", f"✅ 符合預期：建立被拒絕 → {text}")
            return True
        self.log("ERROR", f"建立 Session 失敗：{text}")
        return False

    def _do_create_session_fms3(self, expect=None):
        """經由 fms3_api 建立 Session（與前端相同的路徑）：只送 TBOX IMEI，
        操作者與車牌由 fms3_api 依登入者與開通資料帶給 gateway。"""
        tbox = self.entry_tbox_imei.get().strip()
        blocked = self._blocked_reason(tbox)
        if blocked:
            self.log("ERROR", f"⛔ 已阻擋：{blocked} 是韌體組正在使用的設備，禁止發送。請改用假配對")
            return False
        if not (tbox.isdigit() and len(tbox) == 15):
            self.log("ERROR", "經由 fms3_api 時，TBOX IMEI 必須填寫 15 碼數字")
            return False
        if not self.access_token:
            self.log("ERROR", "尚未登入，請先在「1b」按「登入取得 accessToken」")
            return False

        self.log("API", f"[fms3_api] 建立 Session：imei(TBOX)={tbox}")
        try:
            status, parsed, raw = self._fms3_post("/device-command/v0/remote-start", {"imei": tbox})
        except Exception as e:
            self.log("ERROR", f"建立 Session 例外: {e}")
            return False

        code = self._fms3_status(parsed)
        data = (parsed or {}).get("data") or {}
        if code == "0" and isinstance(data, dict) and data.get("sessionId"):
            if expect:
                self.log("ERROR", f"預期被拒絕（{expect}），但實際建立成功：{data['sessionId']}")
                return False
            self.current_session_id = data["sessionId"]
            srdt = data.get("srdtImei")
            self.log("SESSION", f"✅ Session 建立成功！sessionId={data['sessionId']}  state={data.get('state', '')}  配對 SRDT={srdt}")
            self.after(0, self._update_session_label, data["sessionId"])
            if srdt:
                # 自動帶入配對到的 SRDT，之後發送 SRDT 封包與人工排除都用它
                self.after(0, self._set_entry, self.entry_device_id, str(srdt))
            return True

        err_code, text = self._fms3_error_text(parsed, raw, status)
        want = GATEWAY_TO_FMS3_CODE.get(str(expect), str(expect)) if expect else None
        if want and err_code == want:
            self.log("SESSION", f"✅ 符合預期：建立被拒絕 → {text}")
            return True
        self.log("ERROR", f"建立 Session 失敗：{text}")
        return False

    def _set_entry(self, entry, value):
        was = str(entry.cget("state"))
        entry.config(state="normal")
        entry.delete(0, tk.END)
        entry.insert(0, value)
        if was == "disabled":
            entry.config(state="disabled")

    # ── 登入 / 查詢 status（fms3_api） ─────────────────────────────────────

    def _login_thread(self):
        self.btn_login.config(state="disabled", text="登入中...")

        def _run():
            try:
                self._do_login()
            finally:
                self._set_widget(self.btn_login, state="normal", text="🔑 登入取得 accessToken")
        threading.Thread(target=_run, daemon=True).start()

    def _do_login(self):
        name = self.entry_login_name.get().strip()
        password = self.entry_login_pass.get()
        if not name or not password:
            self.log("ERROR", "請輸入登入帳號與密碼")
            return False
        self.log("API", f"[fms3_api] 登入：帳號={name}")
        try:
            status, parsed, raw = self._fms3_post("/auth/v0/sign-in", {"name": name, "password": password}, with_token=False)
        except Exception as e:
            self.log("ERROR", f"登入例外: {e}")
            return False
        data = (parsed or {}).get("data") or {}
        token = data.get("accessToken") if isinstance(data, dict) else None
        if self._fms3_status(parsed) == "0" and token:
            self.access_token = token          # 只放記憶體；不寫檔、不進日誌
            self.after(0, lambda: self.lbl_login_state.config(
                text=f"已登入（{time.strftime('%H:%M:%S')}），token 只存在記憶體", foreground="#2F855A"))
            self.log("API", "✅ 登入成功，已取得 accessToken（內容不顯示）")
            return True
        self.access_token = None
        self.after(0, lambda: self.lbl_login_state.config(text="登入失敗", foreground="#C53030"))
        _, text = self._fms3_error_text(parsed, "", status)   # 不印原始回應，避免洩漏
        self.log("ERROR", f"登入失敗：{text}")
        return False

    def _query_status_thread(self):
        self.btn_query_status.config(state="disabled")

        def _run():
            try:
                self._do_query_status()
            finally:
                self._set_widget(self.btn_query_status, state="normal")
        threading.Thread(target=_run, daemon=True).start()

    def _do_query_status(self):
        """查詢 remote-start/status（以 TBOX）。unified 為 null 代表「尚無資料」。"""
        tbox = self.entry_tbox_imei.get().strip()
        if not (tbox.isdigit() and len(tbox) == 15):
            self.log("ERROR", "查詢 status 需要 15 碼的 TBOX IMEI")
            return False
        if not self.access_token:
            self.log("ERROR", "尚未登入，請先登入取得 accessToken")
            return False
        self.log("API", f"[fms3_api] 查詢 status：imeis=[{tbox}]")
        try:
            status, parsed, raw = self._fms3_post("/device-command/v0/remote-start/status", {"imeis": [tbox]})
        except Exception as e:
            self.log("ERROR", f"查詢 status 例外: {e}")
            return False
        if self._fms3_status(parsed) != "0":
            _, text = self._fms3_error_text(parsed, raw, status)
            self.log("ERROR", f"查詢 status 失敗：{text}")
            return False

        item = self._pick_status_item((parsed or {}).get("data"), tbox)
        self.after(0, self._set_json_text, json.dumps(item if item is not None else parsed.get("data"), ensure_ascii=False, indent=2))
        unified = item.get("unified") if isinstance(item, dict) else None
        if isinstance(unified, dict):
            self.log("API", "status：已取得 unified，已更新畫面")
            self.after(0, self._update_vehicle_ui, unified)
        else:
            self.log("API", "status：unified 為 null → 這台車尚無資料（前端應顯示「尚無資料」）")
            self.after(0, self._reset_vehicle_ui)
        return True

    @staticmethod
    def _pick_status_item(data, tbox):
        """data 可能是陣列或以 IMEI 為鍵的物件，取出屬於這台 TBOX 的那筆。"""
        if isinstance(data, list):
            for it in data:
                if isinstance(it, dict) and str(it.get("imei") or it.get("tboxImei")) == tbox:
                    return it
            return data[0] if data and isinstance(data[0], dict) else None
        if isinstance(data, dict):
            if tbox in data and isinstance(data[tbox], dict):
                return data[tbox]
            return data
        return None

    # ── 模式切換 ────────────────────────────────────────────────────────────

    def _apply_mode(self):
        fms3 = self._is_fms3()
        # 經由 fms3_api 時，操作者與車牌由伺服器依登入者與開通資料帶入，這裡的欄位不會被送出
        for w in (self.entry_operator_id, self.entry_operator_name, self.entry_car_no):
            w.config(state="disabled" if fms3 else "normal")
        self.lbl_tbox.config(text="TBOX IMEI(必填):" if fms3 else "TBOX IMEI(選填):")
        if fms3:
            self.lbl_mode_hint.config(
                text="此模式與前端相同：POST /device-command/v0/remote-start 只帶 TBOX IMEI；會檢查登入、設備開通、配對。"
                     "WebSocket 以 TBOX 訂閱。配對到的 SRDT 會在建立成功後自動填入「SRDT IMEI」，用來發送 SRDT 封包。"
                     "「人工排除」fms3_api 尚無此 API，仍直接呼叫 gateway（需 SRDT IMEI）。")
        else:
            self.lbl_mode_hint.config(
                text="直連 gateway：不檢查登入、開通與配對，操作者與車牌用下方欄位，WebSocket 以 SRDT 訂閱（TBOX 有填則兩者皆可）。")

    def _ws_key(self):
        """WebSocket 的訂閱鍵：經由 fms3_api 時用 TBOX（與前端相同），否則用 SRDT。"""
        if self._is_fms3():
            tbox = self.entry_tbox_imei.get().strip()
            if tbox:
                return tbox
        return self.entry_device_id.get().strip() or DEFAULT_DEVICE_ID

    def _release_thread(self):
        self.btn_release.config(state="disabled")

        def _run():
            try:
                self._do_release()
            finally:
                self._set_widget(self.btn_release, state="normal")
        threading.Thread(target=_run, daemon=True).start()

    def _do_release(self):
        """人工排除：呼叫 gateway 的 release API。回傳 True 表示呼叫成功（不代表一定有排除）。"""
        device_id = self.entry_device_id.get().strip() or DEFAULT_DEVICE_ID
        op_id = self.entry_operator_id.get().strip() or DEFAULT_OPERATOR_ID
        blocked = self._blocked_reason(device_id)
        if blocked:
            self.log("ERROR", f"⛔ 已阻擋：{blocked} 是韌體組正在使用的設備，禁止發送")
            return False
        if self._is_fms3() and not self.entry_device_id.get().strip():
            self.log("ERROR", "人工排除需要 SRDT IMEI：請先成功建立過一次 Session（會自動填入），或手動填入")
            return False
        self.log("API", f"人工排除（直接呼叫 gateway）：imei(SRDT)={device_id}")
        try:
            status, parsed, raw = self._api_post(
                "/device-command/remote-start/release", {"imei": device_id, "operatorId": op_id}
            )
        except Exception as e:
            self.log("ERROR", f"人工排除例外: {e}")
            return False

        data = (parsed or {}).get("data") or {}
        if parsed is not None and "released" in data:
            released = data.get("released")
            sid = data.get("sessionId")
            if released:
                self.log("SESSION", f"✅ 已人工排除 session={sid}，現在可以重新啟動")
            elif sid:
                self.log("SESSION", f"無需排除：session={sid} 目前已可重啟")
            else:
                self.log("SESSION", "查無這台車的 session，無需排除")
            return True

        _, text = self._error_text(parsed, raw, status)
        self.log("ERROR", f"人工排除失敗：{text}")
        return False

    def _update_session_label(self, session_id: str):
        self.entry_session_id.delete(0, tk.END)
        self.entry_session_id.insert(0, session_id)

    def _clear_session(self):
        self.current_session_id = None
        self.entry_session_id.delete(0, tk.END)
        self.log("SESSION", "Session ID 已清除，後續 Inform 將使用 payload 內的 sid 欄位（或預設值）")

    def _get_current_sid(self) -> str:
        """取得目前有效的 sid：優先讀取輸入框的值，沒有則用預設值。"""
        sid = self.entry_session_id.get().strip()
        return sid if sid else "00000000000000000000000000"

    # =========================================================================
    # 流程步驟 Preset
    # =========================================================================

    def _current_presets(self):
        pin = self._scenario_pin if self.auto_play_running else None
        if pin:
            sid, device_id, tbox = pin
            return build_presets(device_id, sid, int(time.time()), tbox)
        device_id = self.entry_device_id.get().strip() or DEFAULT_DEVICE_ID
        tbox = self.entry_tbox_imei.get().strip() or None
        return build_presets(device_id, self._get_current_sid(), int(time.time()), tbox)

    def _manual_presets(self):
        device_id = self.entry_device_id.get().strip() or DEFAULT_DEVICE_ID
        tbox = self.entry_tbox_imei.get().strip() or None
        return build_presets(device_id, self._get_current_sid(), int(time.time()), tbox)

    def _load_flow_preset(self, key: str):
        """將對應流程步驟的 Inform 封包填入 payload 編輯器（手動操作，一律用輸入框的值，不使用情境鎖定值）。"""
        presets = self._manual_presets()
        if key in presets:
            self.txt_payload.delete("1.0", tk.END)
            self.txt_payload.insert(tk.END, json.dumps(presets[key], indent=2, ensure_ascii=False))

    # =========================================================================
    # 情境播放
    # =========================================================================

    def _on_scenario_selected(self):
        idx = self.combo_scenario.current()
        if idx < 0:
            return
        scenario = SCENARIOS[idx]
        lines = []
        for n, step in enumerate(scenario["steps"], start=1):
            kind = step[0]
            if kind == "wait":
                label = f"（等待 {step[1]} 秒）{step[2]}"
            elif kind == "create":
                label = step[1]
            elif kind == "mqtt":
                label = step[2]
            elif kind == "release":
                label = step[1]
            lines.append(f"{n}. {label}")
        self.lbl_scenario_steps.config(text="步驟：" + "　".join(lines))
        expect = scenario.get("expect", "")
        self.lbl_scenario_expect.config(text=("預期畫面：" + expect) if expect else "")
        self._set_auto_status(f"已選擇：情境 {idx + 1}（尚未播放）", "#2B6CB0")

    def _play_scenario_thread(self):
        if self.auto_play_running:
            self.log("WARN", "情境播放已在進行中，請等待完成或按「停止」")
            return
        idx = self.combo_scenario.current()
        if idx < 0:
            return
        scenario = SCENARIOS[idx]
        if scenario_has_mqtt(scenario) and (not self.mqtt_connected or not self.mqtt_client):
            messagebox.showwarning("警告", "此情境需要發送 MQTT，請先點擊「連線 MQTT」！")
            return
        mode = "經由 fms3_api" if self._is_fms3() else "直連 gateway"
        self.log(
            "AUTO",
            f"即將播放：情境 {idx + 1}｜模式={mode}｜MQTT={'已連線' if self.mqtt_connected else '未連線'}"
            f"｜WS={'已連線' if self.ws_connected else '未連線'}｜Session={self.entry_session_id.get().strip() or '（無）'}",
        )
        if not self.ws_connected:
            if not messagebox.askyesno("WebSocket 未連線", "WebSocket 尚未連線，播放時看不到畫面狀態變化。\n仍要播放嗎？"):
                return
        if self.entry_session_id.get().strip():
            self.log("WARN", "目前已有 Session ID：若上一筆尚未結束，建立 Session 會被擋（4003/4037006）；可先「人工排除」或等它結束")
        threading.Thread(target=self._run_scenario, args=(scenario,), daemon=True).start()

    def _stop_scenario(self):
        if self.auto_play_running:
            self._stop_play = True
            self.log("AUTO", "已要求停止，將在目前步驟結束後中止")

    def _send_preset(self, key):
        """（背景執行緒）依目前 Session / IMEI 產生並發送一筆 Inform。"""
        presets = self._current_presets()
        payload = presets[key]
        self.after(0, lambda: (self.txt_payload.delete("1.0", tk.END),
                               self.txt_payload.insert(tk.END, json.dumps(payload, indent=2, ensure_ascii=False))))
        return self._publish_payload(payload, tag="AUTO")

    def _run_scenario(self, scenario):
        self.auto_play_running = True
        self._stop_play = False
        self._scenario_pin = None
        self._set_widget(self.btn_play, state="disabled")

        steps = scenario["steps"]
        total = len(steps)
        self.log("AUTO", f"▶ 開始情境：{scenario['title']}")
        ok = True
        for idx, step in enumerate(steps, start=1):
            if self._stop_play:
                self.log("AUTO", "⏹ 情境已被停止")
                ok = False
                break

            kind = step[0]
            if kind == "create":
                label = step[1]
                expect = step[2] if len(step) > 2 else None
            elif kind == "mqtt":
                label = step[2]
            elif kind == "release":
                label = step[1]
            else:
                label = step[2]
            self._set_auto_status(f"[{idx}/{total}] {label}")
            self.log("AUTO", f"[{idx}/{total}] {label}")

            if kind == "create":
                if not self._do_create_session(expect=expect):
                    ok = False
                    break
                self._pin_scenario_target()
            elif kind == "mqtt":
                if self._scenario_pin is None:
                    self._pin_scenario_target()
                if not self._send_preset(step[1]):
                    ok = False
                    break
            elif kind == "release":
                if not self._do_release():
                    ok = False
                    break
            elif kind == "wait":
                seconds = int(step[1])
                for remain in range(seconds, 0, -1):
                    if self._stop_play:
                        break
                    self._set_auto_status(f"[{idx}/{total}] {label}（剩 {remain} 秒）")
                    time.sleep(1)
                continue

            if idx < total:
                time.sleep(AUTO_PLAY_STEP_DELAY)

        self.auto_play_running = False
        self._scenario_pin = None
        self._stop_play = False
        self._set_widget(self.btn_play, state="normal")
        if ok:
            self._set_auto_status("✅ 情境播放完成", "#38A169")
            self.log("AUTO", "✅ 情境播放完成")
        else:
            self._set_auto_status("⚠ 情境已中止（詳見系統日誌）", "#C53030")

    def _pin_scenario_target(self):
        """情境內鎖定 Session ID 與裝置 IMEI：之後的步驟（含長時間等待後的最後一步）
        都送給這個 session，即使播放中手動建立了新 session 也不會誤用。"""
        sid = self._get_current_sid()
        device_id = self.entry_device_id.get().strip() or DEFAULT_DEVICE_ID
        tbox = self.entry_tbox_imei.get().strip() or None
        self._scenario_pin = (sid, device_id, tbox)
        self.log("AUTO", f"情境已鎖定 Session={sid}（之後手動建立新 Session 不會影響本情境）")

    def _set_auto_status(self, text, color="#DD6B20"):
        self.after(0, lambda: self.lbl_auto_status.config(text=text, foreground=color))

    # =========================================================================
    # MQTT 連線
    # =========================================================================

    def _connect_mqtt_thread(self):
        self.btn_connect_mqtt.config(text="🔌 連線中...", state="disabled")
        threading.Thread(target=self._connect_mqtt, daemon=True).start()

    def _connect_mqtt(self):
        host     = self.entry_mqtt_host.get().strip()
        port     = int(self.entry_mqtt_port.get().strip())
        user     = self.entry_mqtt_user.get().strip()
        password = self.entry_mqtt_pass.get().strip()

        self.log("MQTT", f"嘗試連線至 MQTTS {host}:{port} ...")
        try:
            try:
                self.mqtt_client = mqtt.Client(
                    mqtt.CallbackAPIVersion.VERSION1,
                    client_id=f"python_tester_{int(time.time())}"
                )
            except AttributeError:
                self.mqtt_client = mqtt.Client(client_id=f"python_tester_{int(time.time())}")

            if user:
                self.mqtt_client.username_pw_set(user, password)

            self.mqtt_client.tls_set(cert_reqs=ssl.CERT_NONE)
            self.mqtt_client.tls_insecure_set(True)
            self.mqtt_client.on_connect    = self._on_mqtt_connect
            self.mqtt_client.on_disconnect = self._on_mqtt_disconnect
            self.mqtt_client.on_publish    = self._on_mqtt_publish

            self.mqtt_client.connect(host, port, keepalive=60)
            self.mqtt_client.loop_start()
        except Exception as e:
            self.log("ERROR", f"MQTT 初始化失敗: {e}")
            self._set_widget(self.btn_connect_mqtt, text="🔌 連線 MQTT", state="normal")

    def _on_mqtt_connect(self, client, userdata, flags, rc):
        if rc == 0:
            self.mqtt_connected = True
            self.mqtt_auth_fail_count = 0
            self.last_connect_ts = time.time()
            self._set_widget(self.lbl_status_mqtt, text="MQTT: 已連線", bg="#38A169")
            self._set_widget(self.btn_connect_mqtt, text="✅ MQTT 已連線", state="disabled")
            for w in (self.entry_mqtt_host, self.entry_mqtt_port,
                      self.entry_mqtt_user, self.entry_mqtt_pass):
                self._set_widget(w, state="disabled")
            self.log("MQTT", "MQTTS 連線成功！")
        else:
            err_msg = {
                1: "不對應的通訊協定版本", 2: "無效的 Client ID",
                3: "MQTT 服務不可用",      4: "錯誤的 User/Password",
                5: "無權限 (ACL 阻擋)",
            }.get(rc, f"未知代碼 rc={rc}")
            self.log("ERROR", f"MQTT 連線拒絕: {err_msg}")
            self._set_widget(self.btn_connect_mqtt, text="🔌 連線 MQTT", state="normal")

            if rc in (4, 5):
                self.mqtt_auth_fail_count += 1
                if self.last_connect_ts:
                    self.log("WARN", "先前曾連線成功，此次認證失敗，可能是 token 已過期")
                if self.mqtt_auth_fail_count >= 2:
                    self.log("ERROR", f"連續 {self.mqtt_auth_fail_count} 次認證失敗，已停止自動重連")
                    self.mqtt_connected = False
                    try:
                        client.disconnect()
                    except Exception:
                        pass

    def _on_mqtt_disconnect(self, client, userdata, rc):
        self.mqtt_connected = False
        self._set_widget(self.lbl_status_mqtt, text="MQTT: 已中斷", bg="#E53E3E")
        self._set_widget(self.btn_connect_mqtt, text="🔌 連線 MQTT", state="normal")
        for w in (self.entry_mqtt_host, self.entry_mqtt_port,
                  self.entry_mqtt_user, self.entry_mqtt_pass):
            self._set_widget(w, state="normal")
        if self.last_connect_ts:
            duration = time.time() - self.last_connect_ts
            self.log("MQTT", f"MQTT 連線中斷 (rc={rc})，維持 {duration:.0f} 秒")
        else:
            self.log("MQTT", f"MQTT 連線中斷 (rc={rc})")

    def _on_mqtt_publish(self, client, userdata, mid):
        self.log("MQTT_PUB", f"Broker 已確認收到封包 (mid={mid})")

    # =========================================================================
    # MQTT 發送
    # =========================================================================

    def _topic_for(self, payload):
        device_id = self.entry_device_id.get().strip() or DEFAULT_DEVICE_ID
        device_type = "srdt" if "srdt_imei" in payload else "tbox" if "tbox_imei" in payload else "unknown"
        topic_template = self.entry_topic_template.get().strip() or DEFAULT_TOPIC_TEMPLATE
        return topic_template.format(device_id=device_id, device_type=device_type)

    def _publish_payload(self, payload, tag="MQTT_PUB"):
        """（可在背景執行緒呼叫）同步發送一筆 payload，回傳是否成功送進本地佇列。"""
        if not self.mqtt_connected or not self.mqtt_client:
            self.log("ERROR", "MQTT 未連線，無法發送")
            return False
        blocked = self._blocked_reason(self.entry_device_id.get().strip(), payload.get("srdt_imei"), payload.get("tbox_imei"))
        if blocked:
            self.log("ERROR", f"⛔ 已阻擋：{blocked} 是韌體組正在使用的設備，禁止發送")
            return False
        try:
            payload = dict(payload)
            payload["time"] = int(time.time())
            if not payload.get("sid"):
                payload["sid"] = self._get_current_sid()
            topic = self._topic_for(payload)
            result = self.mqtt_client.publish(topic, json.dumps(payload, ensure_ascii=False), qos=1)
            if result.rc != mqtt.MQTT_ERR_SUCCESS:
                self.log("ERROR", f"[{tag}] 發送失敗，代碼: {result.rc}")
                return False
            self.log(tag, f"已送出 {payload.get('info', '')} → {topic}")
            return True
        except Exception as e:
            self.log("ERROR", f"[{tag}] 發送例外: {e}")
            return False

    def _publish_mqtt(self):
        if not self.mqtt_connected or not self.mqtt_client:
            messagebox.showwarning("警告", "MQTT 未連線，請先點擊「連線 MQTT」！")
            return

        blocked = self._blocked_reason(self.entry_device_id.get().strip())
        if blocked:
            messagebox.showerror("已阻擋", f"{blocked} 是韌體組正在使用的設備，禁止發送。請改用假配對。")
            return
        if not self.entry_session_id.get().strip():
            if not messagebox.askyesno("沒有 Session ID", "目前沒有 Session ID，封包會帶預設的全 0 sid，gateway 會找不到 session 而忽略。\n仍要發送嗎？"):
                return

        raw_json = self.txt_payload.get("1.0", tk.END).strip()
        try:
            payload = json.loads(raw_json)
            blocked = self._blocked_reason(payload.get("srdt_imei"), payload.get("tbox_imei"))
            if blocked:
                messagebox.showerror("已阻擋", f"payload 內的 {blocked} 是韌體組正在使用的設備，禁止發送。")
                return
            payload["time"] = int(time.time())

            # 自動帶入最新的 sid（若 payload 裡已有 sid 則保留，否則帶入目前的 session）
            if "sid" not in payload or not payload["sid"]:
                payload["sid"] = self._get_current_sid()

            final_json = json.dumps(payload, indent=2, ensure_ascii=False)
            self.txt_payload.delete("1.0", tk.END)
            self.txt_payload.insert(tk.END, final_json)

            try:
                topic = self._topic_for(payload)
            except (KeyError, IndexError) as e:
                messagebox.showerror("Topic 樣板錯誤", f"格式不正確: {e}")
                return

            result = self.mqtt_client.publish(topic, final_json, qos=1)
            if result.rc != mqtt.MQTT_ERR_SUCCESS:
                self.log("ERROR", f"發送失敗（本地佇列），代碼: {result.rc}")
                return

            self.log("MQTT_PUB", f"已送出至 {topic}，等待 PUBACK...")

            def wait_and_check():
                try:
                    result.wait_for_publish(timeout=5)
                    if not result.is_published():
                        self.log("WARN", f"5 秒後仍未收到 PUBACK (topic={topic})，請確認 ACL 設定")
                except Exception as e:
                    self.log("ERROR", f"等待 PUBACK 例外: {e}")

            threading.Thread(target=wait_and_check, daemon=True).start()
        except json.JSONDecodeError as e:
            messagebox.showerror("格式錯誤", f"JSON 語法無效: {e}")

    # =========================================================================
    # WebSocket 連線
    # =========================================================================

    def _connect_ws_thread(self):
        self.btn_connect_ws.config(text="🔌 連線中...", state="disabled")
        threading.Thread(target=self._connect_ws, daemon=True).start()

    def _connect_ws(self):
        ws_url    = self.entry_ws_url.get().strip()
        device_id = self._ws_key()
        self.log("WS", f"嘗試連線至 WebSocket {ws_url} ...")

        def on_message(ws, message):
            try:
                data = json.loads(message)
                if "data" in data:
                    v_data      = data["data"]
                    incoming_id = self._match_incoming_id(data, v_data)
                    self.log(
                        "WS_RECV",
                        f"裝置={incoming_id or '無法辨識'} | 訂閱={self.subscribed_device_id} | "
                        f"{self._format_broadcast_summary(v_data)}"
                    )
                    if incoming_id and self.subscribed_device_id and incoming_id != self.subscribed_device_id:
                        return
                    if not incoming_id:
                        self.log("WARN", "此筆廣播找不到裝置識別欄位，無法確認是否為目前訂閱的設備")
                    self.after(0, self._update_vehicle_ui, v_data)
            except Exception as e:
                self.log("ERROR", f"WS 解析錯誤: {e}")

        def on_open(ws):
            self.ws_connected = True
            self.subscribed_device_id = device_id
            self._set_widget(self.lbl_status_ws, text="WebSocket: 已連線", bg="#38A169")
            self._set_widget(self.btn_connect_ws, text="✅ WebSocket 已連線", state="disabled")
            self._set_widget(self.entry_ws_url, state="disabled")
            self.log("WS", "WebSocket 連線成功！發送訂閱...")
            ws.send(json.dumps({"action": "SUBSCRIBE_VEHICLES", "device_ids": [device_id]}))

        def on_close(ws, close_status_code, close_msg):
            self.ws_connected = False
            self.subscribed_device_id = None
            self._set_widget(self.lbl_status_ws, text="WebSocket: 已中斷", bg="#E53E3E")
            self._set_widget(self.btn_connect_ws, text="🔌 連線 WebSocket", state="normal")
            self._set_widget(self.entry_ws_url, state="normal")

        def on_error(ws, error):
            self.log("ERROR", f"WS 錯誤: {error}")
            self._set_widget(self.btn_connect_ws, text="🔌 連線 WebSocket", state="normal")

        self.ws_app = websocket.WebSocketApp(
            ws_url, on_open=on_open, on_message=on_message,
            on_error=on_error, on_close=on_close
        )
        self.ws_app.run_forever(sslopt={"cert_reqs": ssl.CERT_NONE, "check_hostname": False})

    def _switch_device(self):
        new_device = self._ws_key()
        if not new_device:
            messagebox.showwarning("警告", "請輸入 IMEI")
            return
        if not self.ws_connected or not self.ws_app:
            messagebox.showwarning("警告", "WebSocket 尚未連線")
            return

        old_device = self.subscribed_device_id
        try:
            if old_device and old_device != new_device:
                self.ws_app.send(json.dumps({"action": "UNSUBSCRIBE_VEHICLES", "device_ids": [old_device]}))
                self.log("WS", f"取消訂閱舊設備: {old_device}")

            self.ws_app.send(json.dumps({"action": "SUBSCRIBE_VEHICLES", "device_ids": [new_device]}))
            self.subscribed_device_id = new_device
            self.log("WS", f"已訂閱新設備: {new_device}")
            self._reset_vehicle_ui()
        except Exception as e:
            self.log("ERROR", f"切換設備訂閱失敗: {e}")

    # =========================================================================
    # 全部重置
    # =========================================================================

    def _reset_all(self):
        mqtt_client = self.mqtt_client
        ws_app      = self.ws_app

        def _do_disconnect():
            if mqtt_client:
                try:
                    mqtt_client.disconnect()
                    mqtt_client.loop_stop()
                except Exception:
                    pass
            if ws_app:
                try:
                    ws_app.close()
                except Exception:
                    pass

        threading.Thread(target=_do_disconnect, daemon=True).start()

        self._stop_play             = True   # 讓進行中的情境在下一步結束
        self.mqtt_client            = None
        self.mqtt_connected         = False
        self.mqtt_auth_fail_count   = 0
        self.last_connect_ts        = None
        self.ws_app                 = None
        self.ws_connected           = False
        self.subscribed_device_id   = None
        self.last_device_ts         = None
        self.current_session_id     = None
        self.access_token           = None
        self.lbl_login_state.config(text="尚未登入", foreground="#718096")

        for w in (self.entry_mqtt_host, self.entry_mqtt_port,
                  self.entry_mqtt_user, self.entry_mqtt_pass, self.entry_ws_url):
            w.config(state="normal")

        self.btn_connect_mqtt.config(text="🔌 連線 MQTT", state="normal")
        self.btn_connect_ws.config(text="🔌 連線 WebSocket", state="normal")
        self.btn_play.config(state="normal")
        self.lbl_status_mqtt.config(text="MQTT: 未連線", bg="#E53E3E")
        self.lbl_status_ws.config(text="WebSocket: 未連線", bg="#E53E3E")

        self.entry_session_id.delete(0, tk.END)

        self.lbl_auto_status.config(text="")
        self._reset_vehicle_ui()
        self.log("SYSTEM", "已重置所有連線與狀態")

    # =========================================================================
    # UI 輔助
    # =========================================================================

    def _reset_vehicle_ui(self):
        self.lbl_ui_state.config(text="等待數據中...", bg="#4A5568")
        self.lbl_bar_text.config(text="Top bar：—")
        self.lbl_door_lock.config(text="未知")
        self.lbl_door_open.config(text="未知", fg="black")
        self.lbl_battery.config(text="0 V")
        self.lbl_engine.config(text=f"熄火（OFF）")
        self.lbl_mileage.config(text="0 km")
        self.lbl_fuel_level.config(text="0 %")
        self.lbl_can_restart.config(text="未知", fg="black")
        self.lbl_retry_count.config(text="0")
        self.lbl_dtc.config(text="DTC 錯誤碼: 無", fg="#4A5568")
        self.lbl_failure_reason.config(text="")
        self.lbl_session_info.config(text="Session：—")
        for lbl in self.check_labels.values():
            lbl.config(bg=CHECK_COLORS["UNKNOWN"])
        self._set_json_text("")
        self.last_unified = None
        self.last_device_ts = None
        self.lbl_freshness.config(text="尚未收到資料", fg="#718096")

    def _tick_freshness(self):
        if self.last_device_ts is not None:
            elapsed = time.time() - self.last_device_ts
            color   = "#38A169" if elapsed < 10 else "#DD6B20" if elapsed < 30 else "#E53E3E"
            suffix  = "（資料可能已過期或已斷線）" if elapsed >= 30 else ""
            self.lbl_freshness.config(text=f"最後更新: {elapsed:.0f} 秒前{suffix}", fg=color)
        self.after(1000, self._tick_freshness)

    def _create_card(self, parent, title, default_val, row, col):
        frame = ttk.Frame(parent, relief="groove", padding=8)
        frame.grid(row=row, column=col, padx=3, pady=3, sticky="nsew")
        parent.columnconfigure(col, weight=1)
        ttk.Label(frame, text=title, font=("Helvetica", 8)).pack(anchor="w")
        lbl = tk.Label(frame, text=default_val, font=("Helvetica", 11, "bold"), anchor="w")
        lbl.pack(anchor="w", pady=(2, 0))
        return lbl

    def log(self, category, msg):
        def _do():
            self.txt_log.config(state="normal")
            self.txt_log.insert(tk.END, f"[{time.strftime('%H:%M:%S')}] [{category}] {msg}\n")
            self.txt_log.see(tk.END)
            self.txt_log.config(state="disabled")
        self.after(0, _do)

    def _set_widget(self, widget, **kwargs):
        self.after(0, lambda: widget.config(**kwargs))

    def _set_json_text(self, text):
        self.txt_json.config(state="normal")
        self.txt_json.delete("1.0", tk.END)
        self.txt_json.insert(tk.END, text)
        self.txt_json.config(state="disabled")

    def _copy_unified_json(self):
        if self.last_unified is None:
            self.lbl_json_hint.config(text="尚未收到資料")
            return
        self.clipboard_clear()
        self.clipboard_append(json.dumps(self.last_unified, ensure_ascii=False, indent=2))
        self.lbl_json_hint.config(text="已複製")

    def _format_broadcast_summary(self, v_data):
        ui_text    = v_data.get("ui_state_text", "未知")
        color      = v_data.get("status_color", "GRAY")
        details    = v_data.get("details", {}) or {}
        lock       = details.get("door_lock", "?")
        door       = "開啟" if details.get("door_open") else "關閉"
        battery    = details.get("battery_voltage")
        battery_txt = f"{battery}V" if isinstance(battery, (int, float)) else "—"
        engine_text = details.get("engine_text") or "—"
        engine     = details.get("engine_status", "?")
        can_restart = v_data.get("can_restart")
        dtc_count  = len(details.get("dtc_errors") or [])
        summary = (
            f"狀態={ui_text}({color}) | TBOX={v_data.get('tbox_imei')} | 頂欄={v_data.get('display_bar_text')} | 門鎖={lock} | 車門={door} | "
            f"電瓶={battery_txt} | 引擎={engine}（引擎磚={engine_text}） | 可重啟={can_restart} | DTC={dtc_count}"
        )
        reason = v_data.get("failure_reason")
        if reason:
            summary += f" | 失敗原因={reason}"
        return summary

    def _match_incoming_id(self, message, v_data):
        """判斷這筆廣播屬於哪個裝置。優先採用事件層的 device_id（= 訂閱時使用的鍵），
        其次看資料裡的 TBOX / SRDT；都沒有再用舊的深度搜尋。"""
        sub_id = self.subscribed_device_id
        candidates = [message.get("device_id")]
        if isinstance(v_data, dict):
            candidates += [v_data.get("tbox_imei"), v_data.get("srdt_imei")]
        candidates = [str(c) for c in candidates if c]
        if sub_id and sub_id in candidates:
            return sub_id
        if candidates:
            return candidates[0]
        return self._extract_incoming_device_id(v_data)

    def _extract_incoming_device_id(self, v_data):
        candidate_keys = ("device_id", "deviceid", "srdt_imei", "tbox_imei", "imei", "vin")

        def search(obj, depth=0):
            if depth > 2 or not isinstance(obj, dict):
                return None
            for k, v in obj.items():
                if isinstance(k, str) and k.lower() in candidate_keys and isinstance(v, (str, int)):
                    return str(v)
            for v in obj.values():
                if isinstance(v, dict):
                    found = search(v, depth + 1)
                    if found:
                        return found
            return None

        return search(v_data)

    def _update_vehicle_ui(self, v_data):
        self.last_unified = v_data
        self._set_json_text(json.dumps(v_data, ensure_ascii=False, indent=2))

        ui_text    = v_data.get("ui_state_text", "未知狀態")
        color_code = v_data.get("status_color", "GRAY")
        bg_map = {
            "GREEN": "#2F855A", "BLUE": "#2B6CB0",
            "RED":   "#C53030", "GRAY": "#4A5568", "ORANGE": "#DD6B20"
        }
        self.lbl_ui_state.config(text=ui_text, bg=bg_map.get(color_code, "#4A5568"))
        self.lbl_bar_text.config(text=f"Top bar：{v_data.get('display_bar_text') or '—'}")

        details  = v_data.get("details", {}) or {}
        lock_val = details.get("door_lock", "UNLOCKED")
        lock_str = "已上鎖 (LOCKED)" if lock_val == "LOCKED" else "解鎖失敗 (LOCK_FAILED)" if lock_val == "LOCK_FAILED" else "解鎖中 (UNLOCKED)"
        open_str = "開啟中 (OPEN)" if details.get("door_open") else "關閉 (CLOSED)"

        self.lbl_door_lock.config(text=lock_str)
        self.lbl_door_open.config(text=open_str, fg="#E53E3E" if details.get("door_open") else "black")
        self.lbl_battery.config(text=f"{details.get('battery_voltage') if details.get('battery_voltage') is not None else '—'} V")
        engine = str(details.get("engine_status", "OFF"))
        engine_tile = details.get("engine_text") or ENGINE_TEXT.get(engine, engine)
        self.lbl_engine.config(text=f"{engine_tile}（{engine}）",
                               fg="#C05621" if engine == "STOPPING" else "black")
        self.lbl_mileage.config(text=f"{details.get('mileage') if details.get('mileage') is not None else '—'} km")
        self.lbl_fuel_level.config(text=f"{details.get('fuel_level') if details.get('fuel_level') is not None else '—'} %")

        can_restart = v_data.get("can_restart")
        if can_restart is None:
            self.lbl_can_restart.config(text="未知", fg="black")
        else:
            self.lbl_can_restart.config(
                text="可重啟" if can_restart else "不可重啟",
                fg="#2F855A" if can_restart else "#E53E3E",
            )
        self.lbl_retry_count.config(text=str(v_data.get("retry_countdown", 0)))

        # 五項檢查燈號
        checks = details.get("checks") or {}
        for key, _ in CHECK_LABELS:
            state = checks.get(key, "UNKNOWN")
            self.check_labels[key].config(bg=CHECK_COLORS.get(state, CHECK_COLORS["UNKNOWN"]))

        # Session / 操作者資訊
        self.lbl_session_info.config(
            text=(
                f"Session：{v_data.get('session_id') or '—'}　日期：{v_data.get('session_date') or '—'}\n"
                f"TBOX：{v_data.get('tbox_imei') or '—'}　SRDT：{v_data.get('srdt_imei') or '—'}\n"
                f"操作者：{v_data.get('operator_name') or '—'}　車牌：{v_data.get('car_no') or '—'}　"
                f"failure_code：{v_data.get('failure_code') or '—'}"
            )
        )

        dtc_errors = details.get("dtc_errors") or []
        if dtc_errors:
            self.lbl_dtc.config(text=f"DTC 錯誤碼: {', '.join(str(x) for x in dtc_errors)}", fg="#E53E3E")
        else:
            self.lbl_dtc.config(text="DTC 錯誤碼: 無", fg="#4A5568")

        reason = v_data.get("failure_reason")
        self.lbl_failure_reason.config(text=f"失敗原因: {reason}" if reason else "")

        ts = v_data.get("timestamp")
        if isinstance(ts, (int, float)):
            self.last_device_ts = ts


if __name__ == "__main__":
    app = FmsTesterApp()
    app.mainloop()
