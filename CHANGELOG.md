# TaskbarZones 1.0

## 语言和隐私

简体中文、英文两个便携版使用相同的程序，分别提供本地化的默认分区、设置、菜单、动效清单和使用说明。已有布局名称保留原文。分享前请使用原始压缩包，避免把个人配置、备份、系统接管记录或日志一起发出。

## 首次使用

- 使用主屏底部居中的「默认布局」。常用分区包含文件资源管理器和记事本，工具分区包含计算器和截图工具，系统分区包含设置和任务管理器。
- 首次启动只使用内置入口，可手动从任务栏导入程序。在「外观」可开启未固定窗口的显示，重置分区只修改当前模式的草稿。
- 设置窗口从任意入口打开时，选框跟随当前页签的实际位置。手动切换保留滑动效果。

## 窗口与分区栏

- 默认优先用 GPU 连续变形整窗，加入边缘抗锯齿、纹理缩小过滤和高刷新率调度。获取第一张纹理前保持整窗完整。DWM 兼容路径按曲线变化分配窄带。
- 通过分区栏还原最小化窗口时反向展开。快速连续切换只让最后的请求取得焦点。
- 自动收展使用连续轮廓，图标逐个收拢，末段再显示手柄。可选彩色分区点、灵动胶囊、极简横条。点击彩点可临时聚焦分区。
- 新增分区折叠、拖动让位、启动弹跳、提醒呼吸、实时窗口卡片逐张展开、玻璃高光、主题过渡及滚轮方向反馈。
- 动效支持总开关、四套预设和 29 个独立设置项。[操作与动效清单](docs/操作与动效清单.html) 覆盖 64 个场景，其中 51 个含过渡。

## 系统和布局

- 指定屏按设备身份匹配，缺屏时暂用主屏。新增按屏全屏避让、混合 DPI 处理、动态渲染负载调整和系统任务栏异常退出恢复。
- 新增科研、股票、编程和日常四套模板。可以创建、复制、重命名和删除工作模式，可通过菜单和可选的 Ctrl + Alt + 1–9 切换。
- 程序与分区可以直接排序。支持跨行定位、按住 Shift 临时锁定布局、同组窗口预览、单独关闭和滚轮选择。
- 新增四套皮肤，支持分区胶囊、底部彩线、图形和悬停标签、独立间距、嵌入式程序图标、圆角容器及三种运行状态。
- 设置整理为五页。配置使用格式 2，可导出全部模式与偏好，导入后检查草稿，再确认保存。

## 升级和已知限制

旧版布局和时长沿用原设置。新安装默认 320 毫秒。保留升级前的独立备份，步骤见 [使用说明](使用说明.txt)。显卡路径不可用时分段绘制仍可能显示阶梯，受保护的窗口使用轮廓。程序实际呈现速度取决于桌面和设备负载。系统任务栏恢复受桌面会话与权限限制。

## English

The Simplified Chinese and English editions share the same executable. Each includes localized menus, settings, default names, [help](QUICKSTART.txt) and a [checklist](docs/Interactions.html). A fresh installation starts with three zones and six Windows shortcuts. It includes GPU Genie and reverse restore, a folding bar, four skins, three handles, independent workspaces, multi-window previews and 29 motion controls. Existing layouts and timing are preserved. Back up your configuration before upgrading. The DWM fallback may show stepped edges. This portable build is unsigned.

- The bar folds into a handle. A matching icon, zone pill, bar center or collapsed handle can receive a minimizing window. Direct3D 11 provides a continuous curve with edge smoothing. The default duration is 320 ms. Hardware and desktop load affect actual pacing.
- Reorder individual apps or entire zones, hold Shift to lock placement, preview multiple windows and use the wheel to switch. Workspaces have independent shortcuts, order, icons and folds. Appearance and system settings are shared.
- Settings cover five pages. The selection indicator follows the active tab on first display. Four motion presets and 29 controls cover 64 interactions, 51 of which use transitions.
- Docking, per-display bars, full-screen avoidance and recovery depend on Windows session state and permissions. Review imported drafts before saving. Share only the original ZIP. See [local data](PRIVACY.md).
