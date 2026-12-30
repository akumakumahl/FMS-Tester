# 遠端啟動 前端串接與測試指南

> 適用環境：**stage**<br>
> 請勿對正式環境（`open.hino-itraq.com.tw`）做任何測試<br>
> 測試工具：`fms_mock_tester.py`（模擬器 v0.83 版）<br>
> 情境與預期畫面見 `fms_mock_tester_scenarios.md`<br>
> 本文件以 **TBOX IMEI** 為所有 API 與 WebSocket 的主體；SRDT 是附屬車機，前端不必要知道它的 IMEI

---

## 1. 這份文件涵蓋什麼

**可以用模擬器測的：**
- 啟動指令的三條路徑：登入、`remote-start`、`remote-start/status`，以及 WebSocket 即時狀態。
- 啟動成功、各種失敗、熄火中、重啟被擋、逾時等 11 個情境的畫面與欄位。
- 前端對未知值、`null`、重連的處理。

**模擬器測不到的（需要真機或另外驗證）：**
- App 退到背景後 WebSocket 中斷、回前景的行為。
- 跨日重置（隔天回到「未啟動」且可重啟）。
- 真實車機的時序與網路狀況。

**目前尚未完成、本文件未涵蓋的功能：**
- 低電壓、行駛／怠速／失聯、授權到期的「不可啟動」判斷，以及啟動歷程（開發中）。
- 低電壓卡片、服務到期卡片、啟動歷程查詢。

---

## 2. 取得與設定

### 2.1 你需要的東西

| 項目 | 說明 | 取得方式 |
|---|---|---|
| 模擬器 | `fms_mock_tester.py` 打包後的執行檔 | 向後端取得 |
| 設定檔 | 與執行檔同層的 `fms_tester_config.json` | 向後端取得，**不要提交到 repo，不要貼到群組** |
| 測試帳號 | stage 的測試登入帳號 | 向後端取得 |
| x-api-key | stage 的 API key | 向後端取得 |
| 測試設備 | 事先配好的假 TBOX 與假 SRDT | 見 2.3 |

### 2.2 設定檔內容

```json
{
  "mqtt_host": "emqx-stage.hino-itraq.com.tw",
  "mqtt_port": 8883,
  "mqtt_user": "（專屬測試帳號，向後端取得）",
  "mqtt_pass": "（向後端取得）",
  "ws_url": "wss://mqtt-gateway-stage.hino-itraq.com.tw/ws",
  "api_base_url": "https://mqtt-gateway-stage.hino-itraq.com.tw",
  "fms3_api_base_url": "https://stage.hino-itraq.com.tw/api",
  "fms3_api_key": "（向後端取得）",
  "login_name": "（測試帳號）"
}
```

- 登入**密碼不會**從設定檔讀取，只能在畫面輸入。
- accessToken 只存在記憶體，不寫檔，也不會顯示在日誌。
- MQTT 帳號是測試專用，權限只限假設備的 topic。**不要使用韌體組的帳號。**

### 2.3 測試設備

後端已經事先建立好假設備與配對。**請只使用分配給你的那一組**，同一組同時被兩個人使用會互相卡住（見第 7 章）。

| 組別 | 使用者 | TBOX IMEI（前端使用） | 用途 | 車隊 | 車號 |
|---|---|---|---|---|---|
| A1 | web | `990000000000001` | 個人測試 | ting_car | MQTT-001 |
| A2 | app 1 | `990000000000002` | 個人測試 | 測試測試 | MQTT-002 |
| A3 | app 2 | `990000000000003` | 個人測試 | 測試測試 | MQTT-003 |
| A4 | 後端 | `990000000000004` | 個人測試 | — | — |
| L1 | 共用 | `990000000000005` | 多車列表（只看，不要啟動） | ting_car | MQTT-005 |
| L2 | 共用 | `990000000000006` | 多車列表（只看，不要啟動） | 測試測試 | MQTT-006 |
| L3 | 共用 | `990000000000007` | 多車列表（只看，不要啟動） | 測試測試 | MQTT-007 |
| S1 | 備用 | `990000000000008` | 某組卡住時換用（尚未開通及配置） | — | — |
| N1 | 負面測試 | `990000000000009` | 未開通，預期 `4033002` | — | — |
| N2 | 負面測試 | `990000000000010` | 已開通但沒有配對，預期 `4033012` | 測試測試 | MQTT-010 |

> SRDT 的 IMEI 不需要記。建立 Session 成功後，模擬器會自動帶入配對到的 SRDT（對應關係：`99000000000000N` ↔ `99000000000010N`）。
> 車牌、車隊等顯示資料依後端開通資料而定。
> **模擬器已內建保護：** 韌體組使用的測試設備（`111111111111133`、`865031065404823`）會被直接擋下，無法發送。

---

## 3. 模擬器基本操作

1. 開啟模擬器，**在「1b. 操作模式」把下拉選單切到「經由 fms3_api（以 TBOX 操作，與前端相同）」**。預設是「直連 gateway」，那個模式不檢查登入與配對，不是前端的路徑。
2. 填 fms3_api URL、x-api-key、帳號、密碼，按「登入取得 accessToken」，日誌要出現「登入成功」。
3. 在「2. Session 管理」填入分配到的 **TBOX IMEI**。
4. 按「連線 MQTT」、「連線 WebSocket」。WebSocket 會以 TBOX 訂閱。
5. 在「3. 情境播放」選一個情境，按「播放情境」；也可以手動按「建立 Session」，再用「4. 手動送單一步驟」逐步送封包。
6. 右側顯示即時畫面；「unified JSON」分頁顯示每次廣播的完整內容，可複製。「🔍 查詢 status」可以查詢快照。
7. 每次測完請讓流程走到最後（情境 1 的最後一步是 E）。
8. 情境 10、11 需要等 3～4 分鐘，畫面上會顯示剩餘秒數；等待期間不要關閉模擬器。
9. 情境下拉選單已鎖住滑鼠滾輪（避免滾過去時換掉情境）。播放前日誌會顯示「即將播放：情境 N」與 MQTT／WS 連線狀態，請先確認。
10. 日誌的 `WS_RECV` 現在會顯示「引擎磚=…」，就是 `details.engine_text`。

---

## 4. API 規格（fms3_api）

Base URL：`https://stage.hino-itraq.com.tw/api`

所有 `/device-command/v0/*` 都必須帶：

| Header | 值 |
|---|---|
| `x-api-key` | stage 的 API key（全小寫） |
| `Authorization` | `Bearer <accessToken>` |
| `Content-Type` | `application/json` |

沒帶或無效 → HTTP 401。App 與網頁兩者都能帶這兩個 header，行為一致。

### 4.1 登入

`POST /auth/v0/sign-in`

```json
{ "name": "0999999999", "password": "******" }
```

成功：

```json
{
  "status": 0,
  "message": "OK",
  "data": {
    "idToken": "...",
    "accessToken": "...",
    "refreshToken": "...",
    "type": "admin_driver",
    "signinMode": "admin"
  }
}
```

### 4.2 遠端啟動

`POST /device-command/v0/remote-start`

```json
{ "imei": "123456789000150" }
```

- `imei` 是 **TBOX** 的 IMEI，15 碼數字。
- 不需要、也不應該帶操作者、車牌或 SRDT；後端會依登入者與開通資料自行帶入。

成功：

```json
{
  "status": 0,
  "message": "OK",
  "data": {
    "sessionId": "01MB02P6RJ13QJQWJC33B3G72R",
    "state": "CHECKING",
    "displayStatus": "SAFETY_CHECKING",
    "imei": "123456789000150",
    "srdtImei": "779998888877788",
    "command": "REMOTE_CHECK_CAR_STATUS"
  }
}
```

> 成功只代表「指令已建立並下發」，不代表車輛已啟動。實際結果請看 WebSocket 或 `status`。

**錯誤碼**（以回應中的 `status` 為準）：

| status | 意義 | 前端建議處理 |
|---|---|---|
| 4001001 | 缺少必要參數 | 開發階段錯誤，不需要給使用者看 |
| 4001002 | 參數格式不正確（IMEI 需為 15 碼數字） | 同上 |
| 4033010 | 設備不存在 | 顯示通用錯誤 |
| 4033002 | 設備未開通 | 顯示「設備尚未開通」 |
| 4033012 | 查無 TBOX 與 SRDT 的配對 | 顯示「此車未安裝遠端啟動設備」 |
| 4037001 | MQTT Gateway 連線失敗 | 顯示通用錯誤，可重試 |
| 4037002 | 指令發佈失敗 | 同上 |
| 4037003 | 設備目前離線 | 顯示「車機離線」 |
| 4037004 | 等待車機回應逾時 | 顯示逾時，可重試 |
| 4037005 | 其他失敗（`message` 帶原因） | 顯示通用錯誤 |
| 4037006 | 該車已有進行中的遠端啟動 | 不要再送；改以 WebSocket 或 `status` 顯示目前狀態 |
| 4037007 | 前一筆尚未確認熄火，暫不可重新啟動 | 按鈕維持不可按；`can_restart` 為 true 後才允許 |
| HTTP 401 | API key 或 accessToken 無效／過期 | 重新登入 |

### 4.3 查詢狀態（快照）

`POST /device-command/v0/remote-start/status`

```json
{ "imeis": ["123456789000150", "123456789000151"] }
```

- 每個元素都是 15 碼 TBOX IMEI；重複的會自動去重。
- 查不到任何資料的車輛，會回一筆佔位資料，其 `unified` 為 `null`。**`unified` 為 `null` 代表「這台車目前尚無資料」，前端請顯示「尚無資料」，不是錯誤。**
- `unified` 有值時，結構與 WebSocket 的 `data` 相同（第 6 章）。

> ⚠️ 本節回應的外層結構（陣列或物件、每筆的欄位名稱）請以實際回應為準。

使用時機：
1. 開啟頁面時先查一次，取得初始狀態。
2. WebSocket 重新連線後先查一次，再繼續接收更新。
3. 不要用輪詢取代 WebSocket。

---

## 5. WebSocket

位址：`wss://mqtt-gateway-stage.hino-itraq.com.tw/ws`

### 5.1 訂閱

連線成功後送出：

```json
{ "action": "SUBSCRIBE_VEHICLES", "device_ids": ["123456789000150"] }
```

- `device_ids` 填 **TBOX IMEI**。
- **每次 SUBSCRIBE 都會取代前一次的訂閱清單**，不是累加。要同時看多台車，請一次送出完整清單。
- 目前沒有取消訂閱的指令；要改清單就重新送一次 SUBSCRIBE。
- 伺服器約每 30 秒送一次 ping，沒有回 pong 的連線會被關閉。瀏覽器與一般 WebSocket 函式庫會自動處理；若你的函式庫不會自動回應，請手動處理。
- 目前沒有驗證機制，請勿在正式環境使用此位址。

### 5.2 收到的事件

```json
{
  "event": "VEHICLE_STATUS_UPDATE",
  "device_id": "123456789000150",
  "data": { }
}
```

| event | 時機 |
|---|---|
| `VEHICLE_STATUS_SNAPSHOT` | 訂閱當下推送一次（若有資料） |
| `VEHICLE_STATUS_UPDATE` | 狀態有變化時推送 |

- 事件的 `device_id` 是你訂閱時用的 IMEI（TBOX）。
- `data` 就是第 6 章的 `unified`。

### 5.3 訂閱時快照的規則

| 情況 | 訂閱後收到 |
|---|---|
| 有進行中的 session，且已有本次車況資料 | 最新快照 |
| 有進行中的 session，但車機還沒回報任何資料 | 「啟動前檢查中」的初始狀態 |
| session 已結束 | 最後一次的結果（歷史快照）；若已跨日則為「未啟動」 |
| 完全沒有資料 | **什麼都不會推** |

最後一種情況，前端沒辦法分辨「沒資料」與「還沒推到」。請在訂閱後**先打一次 `remote-start/status`**，`unified` 為 `null` 就顯示「尚無資料」。

---

## 6. 狀態資料（unified）

### 6.1 欄位

| 欄位 | 型別 | 說明 |
|---|---|---|
| `tbox_imei` | string \| null | TBOX IMEI。前端以此為車輛主鍵 |
| `srdt_imei` | string \| null | SRDT IMEI（附屬車機，僅供參考） |
| `device_id` | string | 內部鍵（= SRDT IMEI），僅為相容保留，**請勿使用** |
| `session_id` | string \| null | 本次遠端啟動的識別 |
| `session_date` | string \| null | 啟動當日（`YYYY-MM-DD`，台北時間） |
| `operator_name` | string \| null | 發起操作者姓名（呼叫當下的快照） |
| `car_no` | string \| null | 車牌（呼叫當下的快照） |
| `timestamp` | number | 這份資料產生時間（Unix 秒） |
| `ui_state` | string | 主狀態，見 6.2 |
| `ui_state_text` | string | 主狀態文案 |
| `status_color` | string | `GREEN`／`RED`／`GRAY`／`ORANGE` |
| `display_bar_text` | string | 車輛列表頂端的簡短文字，見 6.3 |
| `can_restart` | boolean | 是否可再次啟動 |
| `retry_countdown` | number | 目前已下發的點火嘗試次數（名稱容易誤會，實際是次數，不是倒數） |
| `failure_reason` | string \| null | **產品文案**，可直接顯示 |
| `failure_code` | string \| null | 內部原因代碼，僅供除錯與回報，**不要顯示給使用者，也不要拿來做邏輯判斷** |
| `details` | object | 車況明細，見 6.4 |

### 6.2 主狀態

| ui_state | 文案 | 顏色 | 說明 |
|---|---|---|---|
| `FLAME_OUT` | 車輛熄火狀態 | GRAY | 當日沒有啟動紀錄（或跨日重置）。**前端請把 `FLAME_OUT` 與 `unified: null` 視為同一種「閒置」**，顯示「啟動」按鈕 |
| `BEFORE_START_CHECKING` | 啟動前檢查中 | ORANGE | 檢查與通電階段 |
| `VEHICLE_STARTING` | 車輛啟動中 | GREEN | 引擎已點火，等待車況回報 |
| `CHECK_RESULT_OK` | 檢查結果正常 | GREEN | 已取得車況且正常 |
| `CHECK_RESULT_ABNORMAL` | 檢查結果異常 | **RED** | 已取得車況但有異常（以設計稿為準，已由橘改紅） |
| `START_FAILED` | 啟動失敗 | RED | 檢查未通過或啟動失敗 |
| `ABNORMAL` | 發生異常，緊急熄火 | RED | 過程中出現異常，系統已緊急熄火 |

### 6.3 頂欄文字 `display_bar_text`

只有五種：`啟動中`、`運轉中`、`熄火中`、`熄火狀態未知`、`已熄火`。

- **「熄火中」會出現在任何結束狀態之後、TBOX 還沒確認熄火的期間**，不限於正常流程，此時 `can_restart` 一定是 `false`。
- **「熄火狀態未知」**：進入「熄火中」後 3 分鐘（暫定）仍未收到 TBOX 熄火確認時出現，四種結束狀態（檢查結果正常／異常、啟動失敗（已通電）、緊急熄火）共用同一規則。session 同時結束，`can_restart` 為 `true`（可再次啟動）；若 TBOX 之後才回報熄火，會自動變回「已熄火」。
- `can_restart` 變成 `true` 的時機是「TBOX 確認熄火」，或前一筆從未通電。

### 6.4 `details`

| 欄位 | 說明 |
|---|---|
| `engine_status` | `OFF`（已熄火）／`STARTING`（已通電、尚未點火）／`ON`（運轉中）／`STOPPING`（熄火中） |
| `engine_text` | **引擎磚要顯示的文字，後端決定，前端直接顯示、不要自行推導**：`熄火`／`通電（未啟動）`／`啟動中`／`熄火狀態未知` |
| `checks` | 啟動前五項檢查，每項為 `PASS`／`FAIL`／`UNKNOWN`：`door_lock`、`door_closed`、`key_removed`、`battery_ok`、`handbrake_ok` |
| `door_lock` | `LOCKED`／`UNLOCKED`／`LOCK_FAILED`／`null` |
| `door_open` | boolean \| null |
| `key_inserted` | boolean \| null |
| `handbrake_on` | boolean \| null |
| `alarm_set` | SRDT 回報的防盜警戒狀態（有回報 `alarm=1` 才為 `true`；舊韌體沒有此欄位時為 `false`） |
| `battery_voltage` | 伏特，數字或 `null`。低電壓門檻為 **23V**；判斷請用 `checks.battery_ok`，不要自己比數字 |
| `mileage` | 里程，數字或 `null` |
| `fuel_level` | 油量百分比，數字或 `null` |
| `dtc_errors` | 故障碼陣列，可能為空 |
| `start_time` | SRDT 回報的計時起點（Unix 秒）或 `null` |

### 6.4.1 狀態組合表（前端顯示用）

`ui_state` × 頂欄 `display_bar_text` × 引擎磚 `details.engine_text`（後端實際可能輸出的全部組合）：

| ui_state | 色 | 頂欄 | 引擎磚 | can_restart | 情境 |
|---|---|---|---|---|---|
| `FLAME_OUT`／`unified:null` | GRAY | 已熄火 | 熄火 | true | 當日沒有啟動紀錄 |
| `BEFORE_START_CHECKING` | ORANGE | 啟動中 | 熄火 | false | 檢查中（尚未通電） |
| `BEFORE_START_CHECKING` | ORANGE | 啟動中 | 通電（未啟動） | false | ACC 已 ON，等 TBOX／點火 |
| `VEHICLE_STARTING` | GREEN | 運轉中 | 啟動中 | false | 已點火；倒數 `start_time`+7 分由前端算 |
| `CHECK_RESULT_OK` | GREEN | 熄火中 | 啟動中 | false | 檢查完成，已下熄火指令，等熄火確認（引擎仍在運轉） |
| `CHECK_RESULT_OK` | GREEN | 熄火狀態未知 | 熄火狀態未知 | **true** | 3 分鐘仍未確認熄火，session 已結束 |
| `CHECK_RESULT_OK` | GREEN | 已熄火 | 熄火 | true | 已確認熄火 |
| `CHECK_RESULT_ABNORMAL` | RED | 熄火中 | 啟動中 | false | 有 DTC，等熄火確認（引擎仍在運轉） |
| `CHECK_RESULT_ABNORMAL` | RED | 熄火狀態未知 | 熄火狀態未知 | **true** | 同上，逾時 |
| `CHECK_RESULT_ABNORMAL` | RED | 已熄火 | 熄火 | true | 已確認熄火 |
| `START_FAILED` | RED | 已熄火 | 熄火 | true | 前置檢查失敗／SRDT 無回應（從未通電，失敗當下即終態）；或通電後失敗且已確認熄火 |
| `START_FAILED` | RED | 熄火中 | 通電（未啟動） | false | 通電後失敗，等熄火確認 |
| `START_FAILED` | RED | 熄火狀態未知 | 熄火狀態未知 | **true** | 同上，逾時 |
| `ABNORMAL` | RED | 熄火中 | 啟動中 | false | 緊急熄火，等熄火確認 |
| `ABNORMAL` | RED | 熄火狀態未知 | 熄火狀態未知 | **true** | 同上，逾時 |
| `ABNORMAL` | RED | 已熄火 | 熄火 | true | 已確認熄火 |

備註：
- **定義**：頂欄 `display_bar_text` 是「現在正在做的動作」；引擎磚 `engine_text` 是「車輛現在真正的狀態」（熄火＝引擎停止且 ACC off，以 TBOX 熄火確認為準）。因此「熄火中」只會出現在頂欄，熄火信號到之前引擎磚維持原狀態（啟動中／通電（未啟動））。
- **結束**＝收到熄火確認，或等待逾時（3 分鐘）。逾時會回傳「熄火狀態未知」並結束 session，`can_restart` 為 `true`；`ui_state` 維持原本的結果（檢查結果正常／異常、啟動失敗、緊急熄火）。逾時之後若 TBOX 才回報熄火，會變回「已熄火」。
- 極短暫會出現「頂欄 熄火中、引擎磚 熄火、`can_restart=false`」：TBOX 已確認熄火，但 SRDT 的熄火回報還沒到，照後端文字顯示即可。
- 低電壓、行駛中、失聯、授權到期等「不可啟動」判斷：低電壓由 `/power` 提供；這些**目前由前端擋**，後端尚未攔截（上線前補）。

`checks` 說明：
- `UNKNOWN` 代表該項資料還沒收到，不是失敗。
- 燈號取自最後一次收到的車機回報，**可能與 `failure_reason` 不一致**（例如電壓後來恢復正常，燈號變綠，但失敗原因仍是「電瓶電量不足」）。判斷結果請以 `ui_state` 與 `failure_reason` 為準，`checks` 只當輔助顯示。

### 6.5 失敗原因文案（`failure_reason`）

| 文案 | 情況 |
|---|---|
| 防盜器或車門鎖未上鎖 | 前置檢查：未上鎖 |
| 偵測到車門開啟 | 前置檢查或點火時車門被打開 |
| 偵測到鑰匙被插入 | 前置檢查：鑰匙插入 |
| 偵測到煞車被踩動 | 前置檢查：煞車被踩 |
| 電瓶電量不足 | TBOX 回報電壓低於門檻 |
| 車輛未拉手煞車 | 手煞車未拉起 |
| 無法啟動您的車輛 | 通用文案（含 ACC 解鎖失敗、點火確認逾時用盡；這兩種產品尚未定義專屬文案） |
| 遠端啟動設備無回應（車輛電瓶可能為低電壓狀態） | 車機無回應 |
| 發生伺服器連線異常 | 指令下發失敗 |

- `failure_reason` 為 `null` 時請不要顯示文字。**SRDT 逾時自動熄火（情境 9）屬於 `ABNORMAL`，目前沒有失敗文案，`failure_reason` 就是 `null`。**

### 6.6 終態判斷與訂閱管理

前端可能想在「結束」時停止追蹤這台車（不再處理更新、或移出訂閱清單）。請依下列規則判斷，**不要用 `ui_state` 或 `can_restart` 單獨判斷**。

**完全終態**（可停止追蹤這次 session）：

> `unified.session_id` 等於這次 `remote-start` 回傳的 `sessionId`，**且** `display_bar_text` 為「已熄火」，**且** `can_restart` 為 `true`。

| 收到的狀態 | 是否終態 | 說明 |
|---|---|---|
| `CHECK_RESULT_OK`／`CHECK_RESULT_ABNORMAL`／`ABNORMAL` ＋ 已熄火／熄火／`true` | 是 | 已收到 TBOX 熄火確認 |
| `START_FAILED` ＋ 已熄火／熄火／`true` | 是 | 前置檢查失敗或 SRDT 無回應：失敗當下即終態，沒有「熄火中」階段；通電後失敗：TBOX 確認熄火後才是終態 |
| 任何結果 ＋ **熄火狀態未知**／熄火狀態未知／`true` | **半終態** | session 已結束且可再次啟動，但 TBOX 之後才回報熄火時會變回「已熄火」。**請繼續追蹤**，直到收到「已熄火」、使用者離開頁面，或下一次啟動 |
| 任何結果 ＋ 熄火中／…／`false` | 否 | 等待熄火確認（上限約 3 分鐘，之後變成「熄火狀態未知」） |
| `BEFORE_START_CHECKING`、`VEHICLE_STARTING` | 否 | 進行中 |
| `FLAME_OUT`／`unified: null` | 不適用 | 沒有進行中的 session，是閒置狀態 |

**注意事項：**

1. **`ui_state` 不能當終態。** `START_FAILED`、`ABNORMAL` 出現時，引擎可能仍在運轉、尚在「熄火中」。
2. **`can_restart` 不能單獨當終態。** 「熄火狀態未知」時它也是 `true`，之後仍可能變化。
3. **必須比對 `session_id`。** 重新 SUBSCRIBE 時會立刻收到上一筆 session 的「已熄火」快照。若流程是「先訂閱、再送 `remote-start`」，在 POST 回應之前收到的資料都是舊的，不能當成這次已結束。
4. **WebSocket 沒有取消訂閱指令，每次 SUBSCRIBE 都會取代整份清單。** 所謂「切斷某台車」，實際上是重送一份少了它的完整清單，或關閉整條連線。請由單一模組持有訂閱清單，避免多個元件各自送出而互相蓋掉。
5. **斷線後會看不到別人發起的新 session。** 同一台車可由網頁、App、不同帳號啟動。列表頁建議持續訂閱；單車頁在使用者按「啟動」前，先打一次 `remote-start/status` 取得最新狀態。
6. **訊息可能遺失。** 重連或回到前景後，一律先 SUBSCRIBE，再打 `remote-start/status` 補快照；這是漏掉終態訊息時唯一的補救。
7. **跨日。** 過了台北時間 00:00，重新訂閱收到的快照會變成「未啟動且可重啟」，這是正常的重置，不是新的啟動事件。
8. **保底逾時（建議）。** 若超過約 5 分鐘仍沒進入終態或「熄火狀態未知」（例如 TBOX 已確認熄火但 SRDT 熄火回報遺失，目前後端尚無對應逾時），請顯示「狀態異常，請稍後重新查詢」並提供手動重新查詢；不要無限轉圈。此情況的後端處理方式待確認。

---

## 7. 前端處理建議

1. **未知值不要當機**。舊版 App 不會立刻更新，新版又可能新增值。`ui_state`、`engine_status`、`status_color`、`display_bar_text` 遇到不認識的值，請有 fallback（例如顯示灰色與原始文案）。
2. **欄位可能為 `null`**。`failure_reason`、`operator_name`、`car_no`、`details` 內多數欄位都可能是 `null`，不要直接字串串接。
3. **以 `tbox_imei` 為主鍵。**不要使用 `device_id`。
4. **重新連線時**: 先重新送 SUBSCRIBE，再打一次 `remote-start/status` 取得快照，再繼續接收更新，以免畫面停在舊狀態。App 回到前景時也一樣。
5. **「尚無資料」與「啟動前檢查中」不同**。前者 `unified` 為 `null`，後者是已有 session 但車機還沒回報。
6. **按鈕狀態以 `can_restart` 為準**，不要自己推論。收到 `4037006` 或 `4037007` 時，不要重試，改看目前狀態。
7. **啟動指令成功不代表啟動成功**。一律等 WebSocket 或 `status` 的狀態。
8. **按下啟動後不要自行倒數或設逾時**。逾時由後端判定，結果會反映在狀態裡。
9. **跨日：**`session_date` 不是今天（台北時間）時，後端會回「未啟動且可重啟」。前端若自行快取了昨天的狀態，請以新資料為準。

---

## 8. 測試情境

在模擬器的「3. 情境播放」選擇。每個情境的完整逐步表格與預期畫面見 `fms_mock_tester_scenarios.md`。

| # | 情境 | 重點驗證 |
|---|---|---|
| 1 | 成功完整流程（含熄火中 → 可重啟） | 狀態依序變化；D 後頂欄「熄火中」、不可重啟；E 後「已熄火」、可重啟 |
| 2 | 前置檢查失敗：車門未關 | 啟動失敗（紅）、「偵測到車門開啟」、可重啟 |
| 3 | 前置檢查失敗：鑰匙插入 | 啟動失敗（紅）、「偵測到鑰匙被插入」、可重啟 |
| 4 | ACC 解鎖失敗 | 啟動失敗（紅）、通用文案「無法啟動您的車輛」 |
| 5 | TBOX 低電壓 | 啟動失敗、「電瓶電量不足」、電瓶燈號紅、熄火前不可重啟 |
| 6 | 點火時車門被打開 | 緊急熄火（紅）、「偵測到車門開啟」 |
| 7 | 點火確認逾時用盡（約 70 秒） | 點火嘗試次數 1 → 3，之後啟動失敗、通用文案 |
| 8 | 熄火未確認又重發 → 被擋 → 人工排除 → 可重發 | 重發被擋（`4037007`）；人工排除後可重發 |
| 9 | SRDT 逾時自動熄火 | 緊急熄火（紅）、`failure_reason` 為 `null` |
| 10 | 熄火狀態未知（約 4 分鐘） | D 之後約 3 分鐘頂欄與引擎磚變「熄火狀態未知」、可重啟；補送 E 後變「已熄火」 |
| 11 | SRDT 無回應（約 4 分鐘） | 建立後什麼都不送，約 4 分鐘後啟動失敗、「遠端啟動設備無回應…」、可重啟 |

另外請測：
- **負面測試**：用 N1 呼叫 `remote-start` → 預期 `4033002`；用 N2 → 預期 `4033012`；不帶 token → HTTP 401。
- **多車列表**：用 L1–L3 一次訂閱三台，確認列表上各車狀態互不影響。
- **尚無資料**：用從未啟動過的車打 `status`，`unified` 應為 `null`。
- **重連**：測試中途關閉 WebSocket 再重連，確認畫面能回到正確狀態。
- **欄位容錯**：用手動編輯的 JSON 測試 `null` 與未知值。

---

## 9. 常見問題

**Q1. 建立 Session 回 `4037006`（已有進行中的遠端啟動）。**
前一次的 session 還在進行。到模擬器按「查詢 status」看目前狀態。如果是自己上次測試中斷留下的，把情境走完（送 E），或請後端協助人工排除。暫時改用備用組也可以。

**Q2. 回 `4037007`（前一筆尚未確認熄火）。**
前一次已結束，但還沒收到「TBOX 熄火確認」。在模擬器送「E. TBOX 熄火確認」，`can_restart` 就會變成 `true`。

**Q3. 登入成功，建立 Session 卻回 401。**
x-api-key 沒帶或不對，或 token 已過期。重新登入，並確認 `fms_tester_config.json` 裡有 `fms3_api_key`。

**Q4. 建立 Session 成功，但 WebSocket 沒收到更新。**
- 確認 WebSocket 已連線，且訂閱的是 **TBOX** IMEI（不是 SRDT）。
- 確認模擬器的 MQTT 已連線，否則沒有車機封包進來，狀態不會變化。
- 確認使用的是 fms3_api 模式，而不是直連模式。

**Q5. 畫面停在「啟動前檢查中」。**
車機沒有回報。用模擬器手動送「A. 前置檢查通過」。若完全沒送，約 4 分鐘後後端會判定「遠端啟動設備無回應」，變成啟動失敗且可重啟（情境 11）。

**Q6. 兩個人用到同一組設備。**
會互相蓋掉狀態，請各自使用分配到的那一組。

**Q7. 模擬器按「人工排除」。**
目前 fms3_api 還沒有對應的 API，這個按鈕是直接呼叫 gateway，需要 SRDT IMEI（建立過一次 Session 後會自動填入）。這是測試用的功能，正式環境的排除流程尚待產品定義。

---

## 10. 已知限制

- 目前沒有檢查「登入者是否屬於該設備的企業」，任何已登入的帳號都能對任何已開通的設備下指令。上線前會補上。
- WebSocket 沒有驗證。
- 低電壓、服務到期等卡片，以及啟動歷程，尚未提供。
- `alarm_set` 取自 SRDT 回報的 `alarm` 欄位；舊韌體沒有此欄位時為 `false`。
- 失敗原因中，ACC 解鎖失敗與點火確認逾時使用通用文案；SRDT 逾時熄火沒有文案，待產品定義。

---

## 11. 問題回報

回報問題時，請附上：
1. 使用的測試組別與 TBOX IMEI。
2. 發生時間（精確到分鐘）。
3. 模擬器「unified JSON」分頁的內容，或前端收到的原始 WebSocket 訊息。
4. 如果是 API 問題，附上回應的 `status` 與 `message`（**不要附 token、API key 或密碼**）。