# TaskbarZones 1.0 发布与验收

本地构建使用 Windows x64、CPython 3.12.16、PySide6-Essentials 6.12.0、PyInstaller 6.22.3。以下命令在源码目录运行。构建脚本从干净的 Git 提交导出源文件，打包过程不访问远程仓库。

[English](RELEASING.en.md) · [隐私说明](PRIVACY.zh-CN.md)

## 检查

```bat
venv\Scripts\python.exe -m unittest discover -s tests -v
venv\Scripts\python.exe tools\selftest.py
venv\Scripts\python.exe tools\check_recovery.py
```

单元测试与离屏自测使用临时配置或模拟桌面状态。恢复检查启动独立测试进程，模拟正常退出、突然停止和手动接管，并将测试任务栏状态写入临时文件。真实 Windows 任务栏设置保持不变。

在可交互的测试桌面按次序运行以下命令。真实窗口检查短暂显示和最小化专用测试窗口。保持测试窗未被其他应用关闭。显卡专用检查需要可用的本地 D3D11、DWM 和窗口图形捕获，图形能力不足时另测兼容模式。

```bat
venv\Scripts\python.exe tools\check_motion.py
venv\Scripts\python.exe tools\check_motion.py --dark
venv\Scripts\python.exe tools\check_minimize.py --require-gpu
venv\Scripts\python.exe tools\check_minimize.py --dwm
venv\Scripts\python.exe tools\check_desktop.py --require-gpu
venv\Scripts\python.exe tools\check_settings.py 0
venv\Scripts\python.exe tools\check_curve.py
venv\Scripts\python.exe tools\check_relay.py
venv\Scripts\python.exe tools\check_composition.py
venv\Scripts\python.exe tools\check_stability.py --long
```

- `check_motion` 检查菜单、设置控件、搜索、滑块、提示和收展。仅手动指定 `--frames` 时会把程序自绘的合成控件样本放入本地测试目录。
- `check_minimize` 使用独立测试进程，记录真实最小化事件、单次触发、提交、回收与跨屏定位。`--fast-screen` 选择第二块屏做 220/320 毫秒测试。
- `check_desktop` 核实实时预览、切换、单窗关闭、反向展开、最大化、全屏避让和工作模式。前台窗口查询限定到测试窗。`check_settings` 可传屏幕序号，验证五个页签直接进入时的首帧和停稳位置，再复测预览、取消、保存和备份。
- `check_curve` 比较实际着色器输出与理想边缘。`check_relay` 轮换三种纯色，取样验证来源。`check_composition` 只观测本进程渐变测试浮层的中心像素。分别记录程序提交数、合成帧取样和采样间隔。实际显示器扫描输出需要独立硬件测量。
- `check_stability` 测试进程身份不符、播放途中启用窗口保护、重复收展后的 GDI、USER、句柄和顶层窗口数。结果只代表被测环境和运行次数。

双屏环境可使用进程级 Qt 缩放因子复测。在独立命令提示符中运行以下命令，换一轮时调换两个数值。本方法不会改动 Windows 的实际 DPI，硬件热插拔、真实系统设置写入、其他显卡和断电恢复需在适用环境单独验证。

```bat
set "QT_SCREEN_SCALE_FACTORS=1.25;1.5"
venv\Scripts\python.exe tools\check_minimize.py --require-gpu
venv\Scripts\python.exe tools\check_desktop.py --require-gpu
venv\Scripts\python.exe tools\check_settings.py 1
set "QT_SCREEN_SCALE_FACTORS="
```

## 构建

发行版显示名称为 TaskbarZones 1.0。Windows 文件属性中的产品版本和文件版本显示为 1.0，数值资源补齐为 1.0.0.0。配置格式编号独立于发行版编号，保留为 2。

1. 同步应用版本、变更记录、双语文档、操作清单、示例、许可和第三方声明。
2. 排除真实配置、备份、接管凭据、日志、桌面截图、虚拟环境和本机路径。文档截图只渲染默认布局下的应用控件，逐张核对内容与 PNG 元数据后更新白名单中的 SHA-256。批处理采用纯 ASCII 与 CRLF 行尾。
3. 审阅并提交文件。确认 Git 工作树干净，目标版本目录尚未生成。在独立的构建环境使用以下命令。

```bat
venv\Scripts\python.exe -m pip install PySide6-Essentials==6.12.0 PyInstaller==6.22.3
venv\Scripts\python.exe tools\build_release.py
```

输出位于 `dist/<版本>-public/`。构建脚本按文件白名单从干净提交中提取源码，去掉归档注释、提交标识、原文件时间与附加字段。它先比较两种语言的内置配置与示例，再构建一次应用，核实运行库与输入文件一致。两个 Windows 包分别写入 `zh-CN`、`en-US` 和对应的 `config.example.json`，双语源码包默认中文。修改许可、模板、用户界面或文件白名单后重新执行检查。程序内部和第三方组件自带的公开许可、厂商构建元数据保留原样。

核验源码包和两个 Windows x64 便携包与 SHA256SUMS.txt 一致。在新的可写目录分别解压三份包，复跑源码包单元测试，检查可执行文件版本信息、Qt 平台与图像插件和离线帮助。退出其他实例后，先在无配置的新目录启动便携版，核对首次生成的配置与随包默认配置一致，且不含本机固定项和个人路径。再验证单实例、测试窗口缩入、正常退出、再次启动及旧配置兼容性。构建目录已经存在时应先确认旧工件的归属，避免覆盖。

## 分发边界

使用经过验收的同一提交建立本地版本标签。公开分发前另行确认仓库归属、可见性、披露渠道、许可及签名状态。保留许可原文和 [第三方说明](THIRD_PARTY_NOTICES.md) 中的源码获取方式。未签名的版本在说明中明确标注。构建和本地标签操作不会创建在线发布。

## Windows 构建验证与代码签名

从 GitHub Actions 在公开仓库主分支手动运行 **Windows release verification**。保留默认选项，关闭请求签名。工作流校验固定版本的 CPython 和 `tools/requirements-windows.lock` 中的依赖，执行测试，检查中英文便携包及源码包，并在摘要中记录主程序校验值。默认模式不保存构建产物，不使用签名密钥，也不会发布版本。

在干净的工作副本中，使用相同版本的独立 Windows x64 Python 可复核待签文件。

```bat
python -m pip install --only-binary=:all: --require-hashes -r tools/requirements-windows.lock
python -m unittest discover -s tests -v
python tools/build_release.py
python tools/prepare_signing.py
```

请先阅读[代码签名政策](CODE_SIGNING.md)。维护者须在 GitHub 和 SignPath 启用多因素认证。正式获批后，仅授权 SignPath GitHub App 访问本仓库，关联受信任的 GitHub 托管构建，在 SignPath 导入 `tools/signpath-artifact.xml`，设置逐次人工批准。构建账户仅有提交权限。送签的 ZIP 根目录中只允许一个主程序。

为审核过的主分支构建配置受保护的 GitHub 环境 `signpath-release`。将提交令牌存入环境密钥 `SIGNPATH_API_TOKEN`，按获批账户填写环境变量 `SIGNPATH_ORGANIZATION_ID`、`SIGNPATH_PROJECT_SLUG`、`SIGNPATH_SIGNING_POLICY_SLUG` 和 `SIGNPATH_ARTIFACT_CONFIGURATION_SLUG`。完成以上核验前，仓库变量 `SIGNPATH_FOUNDATION_ENABLED` 保持未设置。正式启用时设为 `true`，仓库所有者方可主动勾选请求签名，在 SignPath 中逐项核对提交、版本和未签名文件摘要后手动批准。

签名结果只供复核。确认签名前后的程序内容一致后，将已验证的文件放入两个便携包，更新说明及校验清单，重新测试，再以新版本发布。工作流不会改动 GitHub Release。参考 [GitHub 集成指南](https://docs.signpath.io/trusted-build-systems/github)和[文件限制规范](https://docs.signpath.io/artifact-configuration/reference)。
