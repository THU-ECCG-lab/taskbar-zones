# Code signing policy

**TaskbarZones 1.0 is unsigned.** The English and Simplified Chinese Windows packages contain the same executable. The proposed signing process below applies only to future releases. No SignPath certificate has been granted to this project. Check release notes for the status of each build.

If the Foundation accepts the project, signed releases will carry this credit:

> Free code signing provided by [SignPath.io](https://about.signpath.io/), certificate by [SignPath Foundation](https://signpath.org/).

## Who reviews a release

This repository has one maintainer. The roles refer to the owner of this repository on GitHub.

| Role | Assigned to | Responsibility |
| --- | --- | --- |
| Author and committer | Repository owner | Maintain the application, locked build inputs and release scripts. |
| Reviewer | Repository owner | Review all outside contributions before merging, including changes to workflows and dependencies. |
| Signing approver | Repository owner | Check the source revision, build logs, executable name, version and digest before manually approving each signing request in SignPath. |

All team members must use multi-factor authentication on GitHub and SignPath. The build identity may submit a request only. It cannot approve a release. This single-maintainer process provides no independent second reviewer.

## What can be signed

1. A maintainer starts the Windows workflow on the reviewed main branch. A standard GitHub-hosted runner tests and builds a clean source snapshot, checks the two default layouts, and verifies the packaged runtime files.
2. Only the project's own `TaskbarZones.exe` may be submitted. Both language packages must contain identical executable bytes. The proposed SignPath policy constrains the product name, original filename and both version strings. Python, Qt, PySide, other dependencies and user settings are excluded from the signing request.
3. After approval, verify the Windows Authenticode signature, publisher, timestamp and file identity. Include the verified executable in both packages, test them again and generate new SHA-256 checksums before publishing a new version. Never replace an existing release silently.

## Privacy and verification

See the [privacy policy](PRIVACY.md) for local files, Windows integration and network use. No settings or window captures are collected for code signing. Obtain the original release ZIP and compare it with the published SHA-256 manifest. A checksum alone does not authenticate the publisher. For a signed release also check **Properties → Digital Signatures** on the extracted executable.

---

## 代码签名政策

**TaskbarZones 1.0 尚未签名。** 中英文便携包使用同一个主程序。以下流程供以后获批的版本使用，目前项目尚未获得 SignPath 签名资格。请以各版发布说明为准。

| 角色 | 责任人 | 职责 |
| --- | --- | --- |
| 作者与提交者 | GitHub 仓库所有者 | 维护程序、构建依赖清单和发布脚本。 |
| 审核者 | GitHub 仓库所有者 | 合并前检查所有外部贡献，包括工作流和依赖变更。 |
| 签名批准者 | GitHub 仓库所有者 | 核对提交、构建日志、文件名、版本和摘要后，在 SignPath 中逐次手动批准。 |

当前为单人维护，三个角色由同一人承担，没有独立的第二审核人。所有成员须在 GitHub 和 SignPath 启用多因素认证。构建账户只允许提交申请，不能批准签名。

维护者在 GitHub 托管的 Windows 环境中测试并构建已审核的主分支。只有中英文包中的 `TaskbarZones.exe` 完全一致，且产品名、原始文件名和版本信息均符合限制时，才可送签。第三方运行库、个人设置和窗口内容均不送签。若获批，免费签名服务由 SignPath.io 提供，证书署名为 SignPath Foundation。发布前须验证签名、发布者、时间戳和文件身份，重新打包、测试并计算校验值。

参阅[隐私政策](PRIVACY.zh-CN.md)。请下载原始 ZIP 并核对 SHA-256。校验值本身不能证明发布者身份。对已签名的版本，还应在主程序的“属性 → 数字签名”中查看验证结果。
