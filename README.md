# FMS-Tester

FMS 車機模擬器 & 狀態視覺化工具：模擬 SRDT / TBOX 透過 MQTT 發送 Inform 封包，並透過 WebSocket 即時顯示車輛狀態。

## 檔案說明

| 檔案 | 用途 |
| --- | --- |
| `fms_mock_tester.py` | 主程式（Tkinter GUI） |
| `requirements.txt` | Python 套件需求 |
| `.github/workflows/test-macos.yml` | 用 GitHub Actions 打包 macOS `.app` |
| `FMS_Tester.spec` | 本機用 PyInstaller 打包單一執行檔用（GitHub Actions 沒有用到） |
| `fms_tester_config.json` | 連線設定檔（不放進 repo，見下方說明） |

## 本機直接執行

```bash
pip install -r requirements.txt
python fms_mock_tester.py
```

## 設定檔 `fms_tester_config.json`

程式啟動時會讀取同一層的 `fms_tester_config.json`，找不到就使用程式內的預設值，也可以在畫面上手動輸入。

| 執行方式 | 設定檔要放的位置 |
| --- | --- |
| 直接執行 `.py` | 跟 `fms_mock_tester.py` 同一層 |
| Windows `.exe` | 跟 `FMS_Tester.exe` 同一層 |
| macOS `.app` | 跟 `FMS_Tester.app` 同一層（**不是**放進 app 裡面） |

範例：

```json
{
  "mqtt_host": "emqx-stage.hino-itraq.com.tw",
  "mqtt_port": 8883,
  "mqtt_user": "",
  "mqtt_pass": "",
  "ws_url": "wss://mqtt-gateway-stage.hino-itraq.com.tw/ws",
  "api_base_url": "https://mqtt-gateway-stage.hino-itraq.com.tw",
  "topic_template": "v1/remote-start/status/{device_id}"
}
```

> ⚠️ 設定檔裡有帳號密碼，請勿 commit 進 repo。

## 用 GitHub Actions 打包 macOS App

Workflow 只能手動觸發，每次會同時打包兩個版本：

| Artifact 名稱 | 適用機型 |
| --- | --- |
| `FMS_Tester-macOS-arm64` | Apple Silicon（M1 / M2 / M3 / M4…） |
| `FMS_Tester-macOS-x86_64` | Intel Mac |

不確定是哪一種：點左上角蘋果選單 →「關於這台 Mac」，晶片顯示「Apple M…」就下載 arm64 版本。

### 1. 觸發打包

1. 把要打包的程式碼 push 到 GitHub。
2. 打開 repo 的 **Actions** 分頁，左側選 **Build macOS App**。
3. 按右上角 **Run workflow**，選擇 branch，再按綠色的 **Run workflow**。
4. 等兩個 job（`Build (x86_64)`、`Build (arm64)`）都出現綠色勾勾。

### 2. 下載

1. 點進剛才那次執行。
2. 在頁面最下方的 **Artifacts** 下載對應機型的版本。
3. 下載的檔案要**解壓兩次**：GitHub 會在外面再包一層 zip，解開後裡面的 `FMS_Tester-macOS-<arch>.zip` 再解一次，才會得到 `FMS_Tester.app`。

> Artifacts 預設保留 90 天，過期就要重新打包。

### 3. 第一次執行

App 沒有經過 Apple 正式簽章，從網路下載後第一次打開會被 Gatekeeper 擋下來，用下面其中一種方式解除：

**方法 A：終端機（推薦）**

```bash
xattr -cr /path/to/FMS_Tester.app
```

之後就可以直接雙擊打開。

**方法 B：系統設定**

1. 先雙擊 `FMS_Tester.app`，出現被阻擋的訊息後關掉。
2. 打開「系統設定 → 隱私權與安全性」，往下捲到安全性區塊，按 **強制打開**。
3. 再雙擊一次 app，選擇打開。

> macOS 15（Sequoia）以後，按右鍵選「打開」已經不能繞過 Gatekeeper，要用上面兩種方式。

### 4. 放設定檔

把 `fms_tester_config.json` 放在跟 `FMS_Tester.app` 同一層，例如：

```
~/Applications/FMS-Tester/
├── FMS_Tester.app
└── fms_tester_config.json
```

啟動後在「系統日誌」會看到 `已從設定檔載入連線資訊`，表示有讀到設定檔。

### 常見問題

- **雙擊沒反應**：多半是還沒執行第 3 步。也可以直接從終端機執行 `FMS_Tester.app/Contents/MacOS/FMS_Tester`，錯誤訊息會印在終端機上。
- **M 系列 Mac 跳出安裝 Rosetta 的提示**：表示下載成 x86_64 版本了，改下載 arm64 版本就好。
- **日誌顯示找不到設定檔**：確認設定檔是放在 `.app` 旁邊，而不是放進 `.app` 裡面，檔名也要完全一致。
