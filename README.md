# qq-volunteer-sniper 🎯 群二维码 → 自动填表 → 秒级抢志愿

> 监听 QQ 群消息 → 发现报名二维码 → 本地解码 → 浏览器自动填写你的信息 → 自动提交 → 判定结果。
> 参考了开源社区 `qgroup-wjx-filler`、`VolunteerScript`、`wpssubmit` 等同类项目的思路，基于 **OneBot 11（NapCatQQ）+ Playwright** 重写，字段匹配更通用、速度更快、结果判定更可靠。

> 🌐 **开源仓库**：<https://github.com/zutomayo234/qq-volunteer-sniper> —— 不想装 Git 的话，直接到仓库的 **Releases** 页下载 `VolunteerSniper-PC-Portable-v1.1.0.zip`（Windows 一键包，解压出「志愿突击」文件夹）或 `VolunteerSniper-v1.1.0.apk`（Android 客户端）即可。

> ⚠️ **使用前请确认**：仅用于**你自己的账号、你自己的真实信息、个人报名**；遵守学校与报名平台的规则；不要多账号批量刷、不要恶意占名额、不要影响他人正常报名。脚本不绕过验证码/登录/风控。是否允许自动化请先确认学校态度，产生的一切后果由使用者自负。

---

## 0. 🖥️ 可视化控制台（推荐入口 · 傻子都能用）

不用记命令：双击 **`启动面板.bat`**，会自动监听 `0.0.0.0:8788` 并用 Chrome/Edge 独立窗口打开控制台。首次使用先双击一次 **`安装依赖.bat`**（装 `requirements.txt` 里的依赖，含 `aiohttp`、`qrcode`）。

> 面板 = Python `aiohttp` 后端（`gui/server.py`）+ 原生 JS 单页前端（`gui/web/`）+ WebSocket 实时日志 + PWA（可“添加到主屏幕”当 App 用）。

### 0.1 八个页面速览

| 页面 | 能干什么 |
|---|---|
| 🏠 **仪表盘** | 一键「开始/停止/重启引擎」、实时统计（总次数/成功/最近耗时/平均耗时）、实时日志控制台、最近提交结果 |
| ⚙️ **配置** | 表单化修改 `config.yaml`：我的信息（可自定义字段）、QQ/群号、字段匹配规则、选项规则、填表行为；底部还有**高级 YAML 源码**直接编辑。**点保存即写盘，并在引擎运行时自动热重载生效** |
| 👤 **账号** | 查看 NapCat / OneBot 状态、启动 NapCat、获取登录二维码、快速登录列表、一键切换登录 |
| 👥 **群组** | 列出机器人所在的群，开关「监听此群」自动写回 `config.yaml`；配置里有但已不在的群可一键移除 |
| 🧰 **工具箱** | 9 个常用工具：二维码解码、二维码生成并走流程、离线自测(40 项)、QQ 模拟自测(6 项)、本地模拟表单、`probe` 探测表单、单张二维码抢报名、直接链接抢报名、日志查看与结果导出 |
| 💬 **微信** | 微信通知推送（企业微信群机器人等 Webhook，结果出来自动推送）、微信图片消息 Hook 地址与一键测试 |
| 📖 **教程** | 内嵌 9 步图文式上手步骤，从开小号到抢报名全流程 |
| 🔧 **设置** | 手机访问二维码、局域网地址、历史记录条数、微信 Webhook 密钥、填表/浏览器设置、访问令牌 |

### 0.2 第一次用，按这个顺序点

1. 双击 `启动面板.bat` → 浏览器打开 `http://127.0.0.1:8788/`。
2. （若 NapCat 没启动）进 **账号** 页 → 点「启动 NapCat」→ 点「获取二维码」→ 用**小号手机 QQ** 扫码；下次可直接在快速登录列表里点「登录」。
3. 进 **配置** 页，核对「我的信息」和「监听群号」，点底部「保存」。
4. 进 **群组** 页，把志愿群（和服务号/测试群）的「监听」开关打开。
5. 回 **仪表盘** 点「开始」——日志出现“已连接 QQ 机器人”即待命。
6. 群里有人发报名二维码 → 自动解码、填表、提交；结果实时出现在「最近结果」里，也可在 **微信** 页配置通知推送到手机。

### 0.3 手机 / Android 端怎么用

- **同一 WiFi（最简单）**：进面板 **设置** 页 → 「手机访问」区域有二维码和带令牌的链接（形如 `http://<电脑IP>:8788/?token=xxxx`）→ 手机浏览器扫码或手输 → 打开后浏览器菜单选「**添加到主屏幕**」，桌面就多了一个和 App 一样的图标（PWA，含 manifest 与离线壳 Service Worker）。
- **外网访问（不在同一 WiFi）**：在电脑上做内网穿透把 `8788` 端口映射到公网（cpolar / SakuraFRP / frp / Cloudflare Tunnel 均可），手机打开 `http://<公网地址>/?token=<令牌>`。**面板已内置令牌保护**：非本机请求必须带 `?token=` 或 `X-App-Token` 或已写入的 `vs_token` Cookie，否则返回 401 引导页；令牌保存在 `gui/.app_token`，可在设置页复制。
- ⚠️ 手机端是**遥控器/监控屏**：抢报名引擎、Playwright 浏览器、NapCat 都跑在电脑上，所以**报名时电脑要开机、面板和 NapCat 在运行**。Android 原生 APK 不是必须的，PWA 体验已等同 App。

### 0.3b 📱 Android 原生 APK 客户端（`志愿突击-v1.1.0.apk`）

想要真正的 App 图标、不用每次开浏览器：把项目根目录 / `dist/` 里的 **`志愿突击-v1.1.0.apk`**（GitHub Releases 页附件名为 **`VolunteerSniper-v1.1.0.apk`**，约 57 KB，已签名，Android 7.0+）发到手机安装即可（首次需在系统里允许“安装未知来源应用”）。

- **首次打开**会先显示连接引导页并自动弹出「服务器地址」对话框：把电脑面板「设置 → 手机访问」里带 token 的完整链接（形如 `http://192.168.1.100:8788/?token=xxxxxxxx`）粘贴进去，点「连接」即可（自动补全 `http://`）。之后想换地址：右上角 **⋮ → 服务器地址…**。
- APK 是**完全通用**的：默认地址 `DEFAULT_URL` 留空、不内置任何人的 IP/令牌；如果想把固定地址预置给团队，改 `MainActivity.java` 里的 `DEFAULT_URL` 重新打包即可（对话框会自动出现「恢复默认」按钮）。
- 它是个原生 WebView 壳，已打通：网页 `<input type=file>` 选图（解码/上传二维码）、`results.jsonl` 导出保存到手机「下载」目录、JS `alert/confirm` 弹窗、断线时的友好重连页（带重试/改地址按钮）、硬件返回键、右上角菜单（刷新 / 回首页 / 服务器地址 / 用系统浏览器打开）。
- 源码在 `android/`（纯 `android.app.Activity` + WebView，无 Gradle/AndroidX 依赖）；装了 Android SDK 的电脑可重新打包：`python android/build_apk.py`（需要 JDK 17+ 与 Android SDK build-tools/platform，自动查找 `ANDROID_HOME` 以及 `D:\Sdk`、`C:\Android\Sdk` 等常见路径，用 aapt2 + javac + d8 + zipalign + apksigner，产出 `dist/志愿突击-v1.1.0.apk` 并复制到根目录）。
- 已在本机 Android 16 模拟器上实测：安装、加载真实面板、切换标签页、文件选择器、导出文件、菜单与服务器地址对话框全部正常。

### 0.4 QQ 与微信接入说明

- **QQ**：机器人走 NapCatQQ（WebUI `127.0.0.1:6099`，OneBot 11 正向 WS `ws://127.0.0.1:3001`）。面板「账号」页封装了 WebUI 的 `CheckLoginStatus / GetQQLoginQrcode / GetQuickLoginListNew / SetQuickLogin` 等接口；OneBot 地址与 token 从 NapCat 配置自动读取。NapCat 的安装目录与启动脚本会自动探测（`%USERPROFILE%\NapCat\NapCat.Shell`、`C:\NapCat`、`D:\NapCat` 等常见位置），找不到时在面板 **设置** 页手动指定即可。
- **微信 · 结果推送**：在 **微信** 页开启通知并填入 Webhook 地址（企业微信群机器人 `https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=...` 直接可用，发 `{"msgtype":"text","text":{"content":...}}`）。每次抢报名产生结果都会自动推送，点「测试推送」可立即验证。
- **微信 · 图片消息触发报名**：任意能把微信群图片转发出来的网关/机器人，都可 POST 到面板的 Hook：
  ```
  POST http://<电脑IP>:8788/api/wechat/hook?secret=<webhook_secret>
  ```
  支持三种载荷：JSON `{"image_base64":"...","group":"群名","sender":"张三","text":"..."}`、JSON `{"image_url":"https://..."}`、或 `multipart/form-data`（字段 `image` 为图片文件）。密钥在设置页查看/修改，错误密钥返回 403。收到后自动存图 → 解码 → 抢报名，与 QQ 链路完全一致。
  > 说明：微信个人号没有官方开放的“群消息机器人”API，个人号协议库存在封号风险且不随包提供；面板提供的是**通用 Webhook 入口**，你用什么网关（企业微信机器人、自媒体平台、第三方协议库、手机自动化转发）都能接进来。

### 0.4b 💻 让其他电脑也能用（两种方式）

**方式 A：其他电脑直接访问这台电脑的面板（零部署，推荐）**
1. 双击 **`放行防火墙.bat`**（弹 UAC 点“是”，放行 8788 端口）。
2. 面板「设置 → 手机访问」里有带令牌的局域网地址（`http://<本机IP>:8788/?token=…`）。
3. 同一 WiFi/局域网的其他电脑浏览器打开该地址即可（令牌校验，没令牌 401）。
4. 跨网络访问：用 cpolar / SakuraFRP / frp / Cloudflare Tunnel 把 8788 映射到公网，其他电脑用公网地址 + 同一 token 打开。

**方式 B：把整套软件装到另一台 Windows 电脑上**
1. 运行 `python tools/make_release.py` 生成 **`dist/志愿突击-PC便携版-v1.1.0.zip`**（约 240 KB；GitHub Releases 上的同名内容附件为 `VolunteerSniper-PC-Portable-v1.1.0.zip`；打包前会自动做隐私扫描——你自己的真实信息放在 `tools/.privacy_words.txt` 本地词表里（已被 `.gitignore` 忽略），再叠加手机号/18 位学号/32 位令牌正则——命中即中止，且不包含你的 `config.yaml`、`settings.yaml`、`.app_token`、签名密钥、日志等个人数据）。
2. 把 zip 发给另一台电脑，解压后双击 **`使用说明-先看我.txt`** 照着做即可。核心只有一步：双击 **`启动面板.bat`**——
   - 首次会自动建 `.venv` 并安装依赖（官方源失败自动切清华 / 阿里云镜像；本机用无依赖的 Python 3.11 实测 ~3 分钟装完并能启动）；
   - 电脑没有 Python 时会尝试 `winget` 自动装 Python 3.12，失败则提示去 python.org 安装；
   - 目录里没有 `config.yaml` 时会自动从 `config.example.yaml`（脱敏样例：张三）生成，启动即用。
3. 换电脑后 NapCat 路径不用手填：`gui/napcat.py` 的 `detect_napcat_dir()/detect_launcher()` 会自动探测 `%USERPROFILE%\NapCat\NapCat.Shell`、`C:\NapCat`、`D:\NapCat`、`E:\NapCat` 等常见位置；每套安装自动生成各自的访问令牌与微信 Webhook 密钥；NapCat 未安装时点「启动 NapCat」会给出中文引导。
4. 另一台电脑要抢 QQ 群报名，仍需在那台电脑上装 NapCatQQ + QQ 并登录它自己的小号；或者直接用方式 A 遥控这台电脑。

### 0.5 面板相关文件与命令

```
gui/
├── server.py            # aiohttp 服务与全部 REST API（默认 0.0.0.0:8788）
├── engine.py            # 后端核心：配置读写/热重载、引擎进程管理、工具任务、结果监听、微信通知、mock 表单
├── napcat.py            # NapCat WebUI + OneBot 11 封装（含安装目录自动探测）
├── launcher.py          # 启动器：自动建 .venv / 装依赖（官方源失败切清华、阿里云镜像）后启动面板
├── settings.yaml        # 面板自身设置（端口、NapCat 路径、微信密钥、通知开关…）
├── .app_token           # 手机/局域网访问令牌（首次启动自动生成）
└── web/                 # index.html / style.css / app.js / manifest / sw.js / 图标
启动面板.bat             # 双击启动（可加参数：--port 8788 --host 0.0.0.0 --no-open）
安装依赖.bat             # 首次安装依赖
```

命令行启动（可选）：`python gui/server.py --port 8788 --no-open`。修改端口/监听地址后需重启面板生效。

### 0.6 常见问题

- **手机打不开**：确认手机和电脑在同一 WiFi、Windows 防火墙放行 `8788`（首次启动弹窗点“允许”）、链接带 `?token=`。
- **二维码扫出来是空白/过期**：NapCat 未登录时二维码约 2 分钟过期，回账号页重新点「获取二维码」。
- **保存配置后没生效**：引擎在运行时保存会自动热重载（PID 变化）；若引擎未运行，点「开始」即可。
- **想恢复上一次配置**：`config.yaml.bak` 是每次保存前的自动备份，也可用 `/api/config/restore`。
- **微信推送没收到**：先点「测试推送」；企业微信群机器人地址别填错 `key`，且通知开关要打开。

---

## 1. 它是怎么工作的（一条流水线）

```
 QQ群消息(图片/二维码)
        │  ① OneBot 11 正向 WebSocket 实时推送（NapCatQQ）
        ▼
 下载图片 ──► 解码二维码(zxing-cpp) ──► 提取链接
        │
        ▼  ② 已预热的 Playwright 浏览器新建标签页打开链接（拦截图片/字体，快）
 一次 evaluate 抓取全部表单控件（类型/标签/邻近文字/选项…）
        │  ③ 规则匹配：match_rules 填文本、choice_rules 选选项、overrides 精确覆盖
        ▼
 一次 evaluate 填完全部字段（兼容 React/Vue 受控组件）
        │  ④ 按文字自动找"提交"按钮（排除 重置/取消 等）并点击
        ▼
 80ms 轮询 + 提交前文本基线对比 → 判定 提交成功 / 名额已满 / 校验失败 / 结果未知(截图)
        │  ⑤ 同一链接去重，失败可重试，全部写入 run_logs/results.jsonl
        ▼
 控制台打印各阶段耗时
```

### 本地模拟表单实测（`tools/selftest.py` / `tools/selftest_qq.py`，Windows 11 + 系统 Chrome）

| 场景 | 耗时 | 拆分 |
|---|---|---|
| QQ 群消息到达 → 提交成功（主力模式） | **0.50 s** | 下载+解码 0.06s + 页面 0.09s + 填表 0.02s + 提交确认 0.29s |
| 二维码图片文件 → 提交成功（`qr` 命令） | **0.51 s** | 页面 0.08s + 填表 0.02s + 提交确认 0.40s |
| 监听文件夹丢入图片 → 提交成功（`watch` 模式） | **0.57 s** | 解码 0.06s + 页面 0.10s + 填表 0.02s + 提交确认 0.38s |
| 名额已满识别 | 0.32 s | 立即判定 `closed` |
| 信息缺失触发校验失败 | 0.35 s | 立即判定 `validation_failed`，不产生脏提交 |

> 这是本机回环模拟表单的数据（多次运行会有 ±0.1s 波动），用来证明流水线本身足够快。真实学校页面还要加上网络往返与你校网站的响应时间，通常总耗时在 **1~3 秒**；瓶颈在对方服务器，不在脚本。

---

## 2. 目录结构

```
qq-volunteer-sniper/
├── sniper.py                  # 命令行入口：run / url / qr / watch / probe
├── config.example.yaml        # 配置模板（脱敏样例，复制为 config.yaml 后修改；面板首次启动也会自动生成）
├── requirements.txt
├── 启动面板.bat / 安装依赖.bat / 放行防火墙.bat   # Windows 一键脚本
├── android/                   # Android WebView 客户端源码 + 零 Gradle 构建脚本 build_apk.py
├── gui/                       # 可视化控制台（aiohttp 后端 + 原生 JS 前端 + 启动器）
├── sniper/
│   ├── config.py              # 默认配置 + YAML 深度合并 + 正则预编译
│   ├── extract.py             # 二维码文本/群文本 -> 链接（兼容文案+链接、裸域名）
│   ├── qr.py                  # 二维码解码：zxing-cpp -> OpenCV -> pyzbar 自动降级
│   ├── qq.py                  # OneBot 11 WebSocket 客户端（NapCat/LLOneBot…）
│   ├── filler.py              # ★ Playwright 填表引擎 + 字段匹配规则（纯函数可测）
│   ├── runner.py              # 去重、加锁、耗时统计、结果落盘
│   └── log.py                 # 带毫秒时间戳的控制台/文件日志
├── tools/
│   ├── mock_form_server.py    # 本地模拟志愿报名表（离线自测/练手）
│   ├── selftest.py            # 端到端自测（40 项断言）
│   └── selftest_qq.py         # 模拟 OneBot 服务端，自测 run 模式（6 项断言）
└── run_logs/                  # 运行后生成：sniper.log / results.jsonl / shots/*.png
```

---

## 3. 快速开始

### 第 0 步：环境

- Windows 10/11（macOS / Linux 同理），Python 3.10+（实测 3.13）
- 本机装有 Chrome 或 Edge 即可（没有的话执行 `python -m playwright install chromium`）

```bash
cd qq-volunteer-sniper
python -m pip install -r requirements.txt
# 可选：python -m playwright install chromium
```

### 第 1 步：准备 QQ 机器人（OneBot 11 正向 WebSocket）

QQ 官方没有"读群图片"的开放接口，社区通用做法是用 **NapCatQQ**（把 QQ 协议封装成 OneBot 11 服务）：

1. 从 [NapCatQQ](https://github.com/NapNeko/NapCatQQ) 下载 Windows 一键包（NapCat.Shell）或 Docker 镜像，**用 QQ 小号**扫码登录（机器人账号有被风控风险，别用主号）。
2. 打开 NapCat WebUI（默认 `http://127.0.0.1:6099/webui`，登录 token 见启动日志），进入「网络配置」→ 新建 → **WebSocket 服务器**：
   - Host `127.0.0.1`，端口 `3001`
   - Token 自己设一个字符串，例如 `sniper-2026`（要和 `config.yaml` 的 `qq.access_token` 一致）
   - 消息格式选 **array**（数组）
   - 启用
3. 把机器人小号拉进志愿报名群（建议只拉专项群；`qq.group_ids` 里写死群号更稳妥）。
4. 其他支持 OneBot 11 正向 WS 的实现（LLOneBot、Lagrange.OneBot 等）同样可用，把 `qq.ws_url` 指过去即可。

> 界面名称以你安装的 NapCat 版本为准；核心就是：**正向 WebSocket + 端口 + token**。

### 第 2 步：填写配置

```bash
cp config.example.yaml config.yaml
```

打开 `config.yaml`，**至少改这两处**：

```yaml
qq:
  ws_url: "ws://127.0.0.1:3001"
  access_token: "sniper-2026"     # 与 NapCat 里设置的一致
  group_ids: [123456789]          # ← 改成你的志愿群号（强烈建议限定）

profile:
  name: "张三"
  student_id: "20230001"
  phone: "13800000000"
  class: "软工2301"
  gender: "男"
  # …按需填写，键名会被规则引用
```

`choice_rules` 里带 ★ 的是**你想抢的选项偏好**（如时段、校区），按你的目标改：

```yaml
choice_rules:
  - { pattern: '可参与|空闲|多选', prefer: ["周一", "周二"], multi: true }
  - { pattern: '性\s*别|^gender$|^sex$', field: gender }
  - { pattern: '时\s*段|时\s*间|场\s*次|批\s*次|日\s*期', prefer: ["上午", "下午"] }   # ★
  - { pattern: '校\s*区|地\s*点|服务点|岗\s*位|志愿岗位|意向', prefer: ["主校区"] }     # ★
```

### 第 3 步：先用 probe 探测（强烈建议）

拿**目标报名页的真实链接**（或老师之前发过的旧链接/测试表单）跑一次探测，它会生成 `probe_report.yaml`，列出每个控件被匹配成了什么：

```bash
python sniper.py probe "https://报名链接"
```

- 看 `actions`：`#q1 -> 张三`、`select #q5 -> ['上午','下午']`、`check …[value="男"]` … 是否都符合预期
- 看 `unmatched`：有没有没被覆盖的字段
- 看 `suggested_submit`：自动挑中的提交按钮对不对（`重置/取消` 会被排除）

匹配不对就调整 `match_rules` / `choice_rules`；遇到没有原生 `input` 的自定义选项（如问卷星 `.ui-radio`），用 `overrides.fields` 精确覆盖：

```yaml
overrides:
  fields:
    # 按 id/选择器填固定值或变量
    - { url_regex: 'wjx\.cn|wjx\.top', selector: '#q1', action: fill, value: '{{name}}' }
    # 按可见文字点选自定义单选的某一项
    - { url_regex: 'wjx\.cn|wjx\.top', selector: '.ui-radio', action: click_text, text: '男' }
    # 下拉框按偏好顺序选
    - { selector: '#slot', action: select, prefer: ['上午', '下午'] }
    # 直接点击某个元素
    - { selector: '#submit_button', action: click }
```

### 第 4 步：演练（不碰真表单）

```bash
# 终端 A：启动本地模拟报名表
python tools/mock_form_server.py 8765

# 终端 B：把任意一个指向模拟表单的二维码存成图片再跑：
#   也可以直接访问 http://127.0.0.1:8765/form 用手机/网页生成二维码
python sniper.py qr ./测试二维码.png
```

看到 `✔ 提交成功 | 总耗时 0.5s …` 就说明整条链路正常。也可以不装机器人，直接用 `watch` 模式演练：

```bash
mkdir inbox
python sniper.py watch ./inbox      # 把二维码图片丢进 inbox，自动处理
```

### 第 5 步：正式启动

```bash
python sniper.py run
```

启动后会先预热浏览器并连接 OneBot，收到群里的二维码图片后自动完成抢报名；`Ctrl+C` 退出。建议**提前几分钟启动好**，保持电脑不休眠、网络稳定、系统时间准确。

---

## 4. 命令一览

| 命令 | 用途 |
|---|---|
| `python sniper.py run` | 主力模式：监听 QQ 群图片 → 解码 → 填写提交 |
| `python sniper.py watch <目录>` | 监听文件夹中新出现的二维码图片（不装机器人的替代方案：把群里的二维码图另存/拖进目录） |
| `python sniper.py qr <图片>` | 用一张本地二维码图片走完整流程（测试/补救） |
| `python sniper.py url <链接>` | 直接对链接执行填写提交 |
| `python sniper.py probe <链接>` | 探测表单控件、输出匹配预览到 `probe_report.yaml` |

- 通用参数 `-c config.yaml`；`progress` 返回码：`qr` / `url` 成功 `0`，未成功 `2`，便于脚本化。
- 每次运行都会写 `run_logs/sniper.log`、`run_logs/results.jsonl`；结果未知/失败时自动截图到 `run_logs/shots/`。

---

## 5. 配置速查（完整注释见 `config.example.yaml`）

### 5.1 QQ 监听 `qq`

| 键 | 说明 |
|---|---|
| `ws_url` / `access_token` | NapCat 正向 WebSocket 地址与 token |
| `group_ids` | 只处理这些群号；留空处理所有群（不建议） |
| `text_keywords` | 可选的附加文字过滤：图片消息附带文字含任一关键词才处理（如 `["志愿","报名"]`），减少表情包干扰 |
| `handle_text_url` + `url_allow_regex` | 可选：也识别**文字链接**，只处理域名匹配的链接（默认关闭） |
| `dedupe_seconds` | 同一链接在该窗口内只提交一次，防重复报名 |

### 5.2 字段匹配 `match_rules`

- 每条：`{ pattern: '正则', field: profile的键 }` 或 `{ pattern: '正则', value: '字面量/{{模板}}' }`
- 匹配优先级：先在 `name / id / placeholder / autocomplete / type` 上逐项+拼接匹配；都不中再退到**关联标签与邻近文字**（覆盖问卷星那种 `id=q1` + 旁边标题的写法）
- 已内置常用 10 条：姓名、学号、手机、邮箱、性别、年级、学院、专业、班级、QQ；**自定义字段**只需在 `profile` 加键 + 在这里加一条规则

### 5.3 选择题 `choice_rules`（从上到下，先命中先用，具体规则放前面）

- `field: gender` → 用 `profile.gender` 的值去匹配选项文字
- `prefer: ["上午","下午"]` → 按顺序找包含关键词的选项；单选取第一个命中，多选（`multi: true`）勾选所有命中
- 都没命中时按 `fill.choice_default`：`first`（选第一项，保证能提交）或 `skip`

### 5.4 填写与提交 `fill`

| 键 | 默认 | 说明 |
|---|---|---|
| `headless` | `true` | `false` 显示浏览器窗口，调试点 |
| `browser_channel` | `""`（自动） | 自动顺序：自带 Chromium → 本机 Chrome → Edge；也可写 `chrome` / `msedge` |
| `wait_until` | `domcontentloaded` | 想更快可试 `commit`（靠 `form_wait_ms` 等控件出现） |
| `submit_texts` | 提交报名、立即报名… | 按钮文字优先级（越靠前分数越高，`button`/`input[type=submit]` 优先于普通链接） |
| `submit_negative_texts` | 重置、取消、返回… | 含这些词的按钮直接排除 |
| `success_texts` / `closed_texts` / `error_texts` | 见模板 | 提交后**新出现**才算（与提交前基线做计数对比，页面静态说明文字不会误判） |
| `success_url_regex` | `[]` | 可选：跳转到匹配的 URL 也视为成功 |
| `submit_wait_ms` | `5000` | 提交后等结果的时长；超时 → `timeout_unknown` + 截图 |
| `unknown_as_success` | `false` | 结果未知时是否视为成功（保守默认：否） |
| `block_resources` | `image/media/font` | 拦截资源提速；若页面依赖图片显示选项可清空 |
| `overwrite_existing` | `false` | 已预填内容的输入框是否覆盖 |

**结果状态**：`success` 提交成功 · `already_submitted` 页面提示已提交过（按完成处理） · `closed` 名额已满/已截止 · `validation_failed` 校验未通过（会打印页面错误文案） · `submit_not_found` 没找到提交按钮 · `no_fields` 页面没有可填控件 · `timeout_unknown` 结果未知（看截图） · `error` 出错。

去重策略：`success / already_submitted / closed` 会占用去重窗口；失败类结果自动释放，老师重发同一个二维码还能再试。

---

## 6. 为什么能"几秒内"

1. **浏览器预热**：`run` 模式启动时就启动浏览器、建好 context 和一个常驻空白页；消息来了只需 `new_page + goto`（本地实测开页 ≈ 0.1s）。
2. **拦截无关资源**：默认中止 `image / media / font` 请求，页面更轻（表单二维码由本地解码，不需要页面图片）。
3. **极少的 CDP 往返**：抓取全部控件 1 次 `evaluate`，填写全部字段 1 次 `evaluate`（原生 value setter + `input/change/blur` 事件，React/Vue 受控输入同样生效），提交用真实点击。
4. **快速结果判定**：提交后 80ms 轮询 `body.innerText` 与错误节点、监听弹窗，并与提交前基线做**出现次数对比**，通常 0.2~0.4s 确认结果，不会傻等页面 `load`。
5. **流水线并行**：QQ WebSocket 收发与处理任务分离，图片下载/解码/提交不阻塞心跳；多张图按序处理，单任务加锁避免并发重复提交。
6. **网络侧**：脚本本身几乎没有额外开销，真实报名速度主要取决于目标网站响应和群消息本身的延迟。

---

## 7. 自测

```bash
python tools/selftest.py       # 端到端：模拟表单 + 二维码图 + 真实 Playwright（40 项断言）
python tools/selftest_qq.py    # 假 OneBot 服务端 + run 模式全链路（6 项断言）
```

覆盖：链接提取、二维码解码、10 个字段/下拉/单选/多选/隐藏 input 自定义单选/协议勾选的填写与选项偏好、提交按钮选择（不误点"重置"）、提交成功/名额已满/校验失败三种结果判定、脏提交防护、进程内去重、QQ 鉴权连接、跨群/自身消息过滤、QQ 群消息→提交成功链路与去重。

---

## 8. 常见问题与排查

**Q1：`run` 一直提示"无法连接 QQ 机器人"？**
检查 NapCat 是否已登录并启用 WebSocket 服务器、端口是否 3001、token 是否一致（HTTP 401 就是 token 不对）。`ws://127.0.0.1:3001` 对应的就是 NapCat 里"WebSocket 服务器"的端口。

**Q2：二维码识别失败？**
把图片保存下来用 `python sniper.py qr 图片.png` 单独测。常见原因：图片被压缩得太糊（让对方重发原图/截图）、截到了表情包/非二维码、或者是**微信/QQ 小程序码**（解出来不是 http 链接）。程序会打印解码内容；非链接会明确提示。装了 `zxing-cpp` 后绝大多数清晰二维码都能解，可选再装 `opencv-python-headless` / `pyzbar` 做兜底。

**Q3：字段没填上 / 填错位置？**
先 `probe` 看 `probe_report.yaml` 的 `fields[].label / planned`。调整 `match_rules`（加 `field` 或写死 `value`），或对该站点用 `overrides.fields`（`probe` 报告里的 `selector` 可直接复制）。问卷星 `.ui-radio` 这类非原生控件参考第 3 步的 `click_text` 示例。

**Q4：提交后显示 `timeout_unknown`？**
打开 `run_logs/shots/` 的最新截图看页面实际说了什么，然后：成功文案特殊 → 加进 `success_texts` 或配 `success_url_regex`；表单报错 → 看 `details`/日志里的"校验未通过"文案并补规则；确认无碍可调大 `submit_wait_ms` 或临时开 `unknown_as_success: true`。**结果未知时不会自动重试提交**，避免重复报名。

**Q5：按钮点不到 / 没找到提交按钮？**
`probe_report.yaml` 的 `buttons` 列出了页面所有候选按钮，`suggested_submit` 是自动挑的；不对就加 `overrides` 的 `click` 规则，或扩充 `submit_texts`。若表单由多个步骤组成（翻页式问卷），可在 `overrides` 里点"下一页"……本脚本默认面向单页表单。

**Q6：页面需要登录 / 有图形验证码 / 滑块？**
脚本不处理这些，会自然走到 `validation_failed` / `timeout_unknown`。这类报名请老实手动填。

**Q7：浏览器启动失败？**
`python -m playwright install chromium`，或在 `config.yaml` 设置 `fill.browser_channel: "chrome"`（或 `"msedge"`）。`headless: false` 可直观看到填表过程。

**Q8：想提前填好、到点只点提交？**
不同学校页面差异大，本脚本走"消息到 → 全自动"路线；若需要定时开抢，可在老师发二维码前先 `probe` 拿到链接，再用第三方定时器/计划任务在该时刻执行 `python sniper.py url "<链接>"`。

**Q9：会不会重复报名？**
同一进程内同一链接只提交一次（`dedupe_seconds`）；结果未知不会自动重提；但**不要同时开多个 `run` 进程**。如果学校允许取消/修改，请以学校系统为准。

---

## 9. 参考与致谢

- [OneBot 11 协议](https://github.com/botuniverse/onebot-11) / [NapCatQQ](https://github.com/NapNeko/NapCatQQ)：QQ 群消息接入
- [Playwright for Python](https://playwright.dev/python/)：浏览器自动化
- [zxing-cpp](https://github.com/zxing-cpp/zxing-cpp)：二维码解码
- 同类开源项目思路参考：[qgroup-wjx-filler](https://github.com/Schabe-Antimonfeld/qgroup-wjx-filler)（QQ 群问卷星填写）、[VolunteerScript](https://gitee.com/pokersang/VolunteerScript)（抢志愿者名额）、[wpssubmit](https://github.com/nihaoaic/wpssubmit)（金山表单辅助）
- 开源协议：[MIT License](LICENSE)（可自由使用、修改、分发，请保留版权声明）

再次提醒：请合理、合规使用，仅服务于自己的正常报名。
