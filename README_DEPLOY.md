# FMS 模擬測試工具 - 打包與分享說明

## 為什麼要打包成 exe / app

工具的使用者不全是 RD，直接發 `.py` 需要對方自己裝 Python、裝套件、
處理命令列，門檻太高。打包成單一執行檔後，對方只要雙擊就能跑。

**重要限制**：PyInstaller 沒辦法跨平台打包，Windows 的 exe 要在 Windows
上打包，macOS 的 app 要在 Mac 上打包。你需要各自在一台 Windows 機器
跟一台 Mac 上各做一次打包（跑一次而已，之後只要程式碼沒改就不用重做）。

## 打包步驟

### Windows
1. 需要一台裝好 Python 3.x 的 Windows 機器（沒有的話先去 python.org 裝）
2. 把 `fms_mock_tester.py`、`requirements.txt`、`build_windows.bat` 放同一個資料夾
3. 雙擊 `build_windows.bat`，跑完後執行檔在 `dist\FMS_Tester.exe`

### macOS
1. 需要一台裝好 Python 3.x 的 Mac（建議用 python.org 官方安裝檔，內建 tkinter）
2. 把 `fms_mock_tester.py`、`requirements.txt`、`build_macos.sh` 放同一個資料夾
3. 終端機執行：
   ```
   chmod +x build_macos.sh
   ./build_macos.sh
   ```
4. 跑完後 App 在 `dist/FMS_Tester.app`，可以壓成 zip 再傳給別人

## 分享給測試人員時要一併說明的事

### 1. macOS 使用者第一次打開會被擋
因為沒有付費 Apple 開發者憑證簽章，Gatekeeper 會擋下「無法驗證開發者」。
請對方這樣做（只需要做一次）：
- **右鍵點擊** App -> 選「打開」-> 跳出警告後再按一次「打開」
- 直接雙擊會被拒絕，一定要走右鍵這個流程

### 2. Windows 使用者可能被 SmartScreen / 防毒攔截
未簽章的 PyInstaller exe 常被 Windows SmartScreen 標記為「未知發行者」，
或被防毒軟體誤判。請對方：
- 出現「Windows 已保護您的電腦」時點「其他資訊」->「仍要執行」
- 如果公司防毒直接刪除檔案，需要請 IT 把這個檔案加入白名單

這兩個都是正常現象（沒有花錢買憑證簽章本來就會這樣），不是程式本身有問題。

### 3. 連線設定檔
程式會自動去使用者家目錄找 `fms_tester_config.json`
（Windows: `C:\Users\<使用者名稱>\fms_tester_config.json`，
  macOS: `/Users/<使用者名稱>/fms_tester_config.json`）。

把 `fms_tester_config.json.example` 內容複製一份，改檔名成
`fms_tester_config.json`，填入正確的 broker 帳密，放到自己的家目錄下即可。
找不到設定檔也沒關係，程式一樣能開，只是連線欄位要自己手動輸入。

### 4. 檔案大小
PyInstaller 打包出來的檔案通常 30-60MB 左右（把 Python 直譯器整包塞進去），
這是正常的，不是程式碼本身很肥大。
