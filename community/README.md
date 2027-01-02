# 社区插件与作者反馈

在下表找到插件，点击「反馈问题」直接向作者报告异常或提出建议。请提供插件版本、本体版本和复现步骤，上传日志前移除个人信息。下载、安装、商店问题和作者仓库失效请使用[官方反馈入口](https://github.com/Lanpropro/DD_Monitor_Plugins/issues/new/choose)。

| 插件 | 源码版本 | 作者仓库 | 反馈 |
| --- | --- | --- | --- |
| 高能雷达 · 弹幕爆点 | 1.5.2 | [Nier4ever](https://github.com/NieR4ever/DDM-High-Energy-Radar) | [反馈问题](https://github.com/NieR4ever/DDM-High-Energy-Radar/issues) |
| 画面墙空间音频 | 1.0.11 | [Nier4ever](https://github.com/NieR4ever/DDM-Spatial-Audio) | [反馈问题](https://github.com/NieR4ever/DDM-Spatial-Audio/issues) |
| 声音预录 | 1.6.4 | [Nier4ever](https://github.com/NieR4ever/DDM-Audio-Replay) | [反馈问题](https://github.com/NieR4ever/DDM-Audio-Replay/issues) |
| 弹幕浮窗历史 | 1.3.6 | [Nier4ever](https://github.com/NieR4ever/DDM-Danmaku-History) | [反馈问题](https://github.com/NieR4ever/DDM-Danmaku-History/issues) |
| VUP 雷达 · 虚拟主播开播监控 | 1.5.8 | [Nier4ever](https://github.com/NieR4ever/DDM-VUP-Radar) | [反馈问题](https://github.com/NieR4ever/DDM-VUP-Radar/issues) |
| DD轨迹 | 1.0.2 | [laplace-dragon](https://github.com/laplace-dragon/DDTracker-CE) | [反馈问题](https://github.com/laplace-dragon/DDTracker-CE/issues) |

表中列出本分支已收录的独立项目。可安装版本见[官方 Releases](https://github.com/Lanpropro/DD_Monitor_Plugins/releases)。原有直接投稿插件继续使用官方反馈入口。

## 作者投稿

1. [使用独立模板](https://github.com/Lanpropro/DD_Monitor_Plugin_Template/generate)创建公开的个人仓库，启用 Issues 和 Actions。已有仓库也可以按照[模板](https://github.com/Lanpropro/DD_Monitor_Plugin_Template)组织源码和候选包。
2. 在 `plugin.json` 填写稳定的 ID、名称、简介、版本、GitHub 用户名、最低本体版本、权限、依赖和宿主能力。README 写明操作步骤、数据位置、验收条件和本仓库 Issues 链接。保留作者及第三方许可。
3. 完成测试，提交代码并推送 `v1.0` 等数字版本标签。作者仓库的公开 Release 应含 `<id>-<版本>.zip`。ZIP 内只有一层以插件 ID 命名的根目录，包含入口、清单、README、CHANGELOG、LICENSE、NOTICE.md，可带 icon.png、src 和 assets。
4. 用仓库所有者账号[申请收录](https://github.com/Lanpropro/DD_Monitor_Plugins/issues/new?template=4-community.yml)，保留标题前缀。检查失败时查看申请下的说明，修正版本或地址后编辑原申请。验证通过后在关联的草稿 PR 跟进审核。
5. 在自己的 Issues 处理用户反馈，后续版本更新清单和 CHANGELOG、推送新标签即可。常规扫描安排在每天北京时间 12:00 和 00:00，只读取公开稳定版。已进入审核的版本保持固定，修正包请递增版本。首次审核期间保留原申请和机器人 PR 开放，发布新版稳定包后会自动跟进，新审核单创建成功后再关闭旧单。新版正式可下载后，在相关 Issue 回复修复版本及官方链接。

## 维护者审核

官方按[分级审核与发布指南](release-guide.md)处理候选。首次收录和敏感改动仍需提交人工验收记录。常规代码更新中，L1 需要维护者批准，L2 在最低版 CE 兼容检查和生命周期回归均通过后自动合并并发布。下列步骤适用于人工流程。

- 自动任务使用默认分支的工具，基于最新 develop 生成草稿 PR。首次从申请校验仓库所有者，更新时核对原仓库数字 ID、作者、插件 ID 和已登记版本。已有同 ID、本机内置或已保留的插件由维护者人工处理。作者明确同意后才能把已有投稿迁为独立维护。
- 每个 `community/<id>.json` 记录仓库、Issues、上游版本与提交、候选散列、来源标识和更新开关。登记随源码快照接受同一轮审查。暂停时在 develop 将 `update_check` 改为 false，保留现有源码和下载，恢复时再开启。
- [社区审核工作流](https://github.com/Lanpropro/DD_Monitor_Plugins/actions/workflows/community-review.yml)支持手动填申请编号重试，留空时扫描更新。自动创建 PR 使用 GitHub 的 Actions 创建 PR 权限。机器人创建的 PR 如显示待批准，先审查变更再批准只读 CI。工作流仅核验并生成草稿，人工判断权限声明、许可、代码、升级、禁用和卸载行为。
- 核对固定源码差异、最低版本、依赖、权限和变更记录。在隔离环境按[贡献指南](../CONTRIBUTING.md)执行专项与安装升级测试。验收通过后在同一 PR 的 `docs/changes/<id>.md` 记录证据，更新审核结果后再合入 develop。候选被拒时关闭草稿，同一版本不会自动重开。
- 按[正式发布与归档流程](../CONTRIBUTING.md#新版本发布门槛)将源码集成至 main，从官方标签构建并校验，发布说明保留项目和作者反馈链接。首次发布将 README 的待发布链接换为正式 Release，并同步增量记录和发布来源。确认官网和商店下载、同步 results 后才归档并下架官方旧版。作者的仓库和历史版本由作者管理。

### 收录通知与申请收尾

- **首次投稿**通过校验后，机器人在申请 Issue 中提及并指派 `@Lanpropro`，附上审核 PR 链接。申请和草稿 PR 都会标记 `社区投稿`、`待人工验收`。
- **新版本**在新建的审核 PR 里提及并指派维护者。首次收录期间换版时，机器人还会更新原申请的审核链接。需要人工验收的候选标记 `待人工验收`，其他分级标记 `待维护者处理`，批准条件仍以 [分级审核与发布指南](release-guide.md) 为准。
- **申请检查失败**时，作者可修复的表单、版本或附件问题标记 `待作者修正`，请按提示编辑原申请。遇到权限、分支或审核流程异常，机器人标记 `待维护者处理` 并提醒维护者查看运行日志。只读预检不发送通知。重复执行复用原回复，历史草稿不批量补发。
- **首次发布完成**后，维护者在原申请回复正式版本、下载和作者反馈链接，移除等待标签并关闭申请。仍在等作者新版的首次申请要保持开放。已收录插件根据 `community/<id>.json` 的登记信息检查更新，无需长期保留开放的申请。
