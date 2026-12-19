# 社区插件分级审核与发布

适用于官方插件库的机器人审核 PR。作者照常提交收录申请或发布新版本。社区扫描仍在北京时间 00:00 和 12:00 执行，生成固定候选。发布任务每小时第 23 分钟处理新流程创建的开放 PR，也可用评论立即触发。

## 启用和暂停

默认关闭。先将两个阶段的工具、工作流与测试一起集成到 develop 和 main。在 main 手动运行 [Community release](../.github/workflows/community-release.yml)，填写机器人 PR 编号，保持执行选项关闭。预检不会向远端写入。确认仓库允许 GitHub Actions 创建 PR、允许 merge commit、机器人有权按规则合并、商店签名工作流可用后，由维护者将仓库变量 `DDM_COMMUNITY_RELEASE_ENABLED` 设为 `true`。关闭或移除变量可暂停新任务，已运行的任务应在 Actions 单独取消。

单插件用 [community_policy.json](../tools/community_policy.json) 管理，由维护者在官方 main 审核入库。以下是配置示例，仓库默认没有特殊授权。

```json
{
  "sample_test": {"repository_id": 123, "level": "L2", "paused": false}
}
```

- 首次收录一律为 L0。已收录默认为 L1。长期稳定的插件可经维护者确认登记为 L2，常规审核显示精简差异列表，仍受同一代码审批底线约束。L3 属官方维护渠道，不走此工作流。
- `paused: true` 暂停该插件的社区发布。`community/<id>.json` 的 `update_check: false` 可停用扫描。仓库数字 ID 变化、来源不符、缺少可信基线或未完成上次收尾时停止。
- 既有单父提交的审核 PR 不会自动迁移。保留原记录，按原流程完成或由维护者处理后使用新版本生成审核 PR。不要改写已审核标签。

## 维护者需要做什么

| 分级 | 条件 | 操作 |
| --- | --- | --- |
| 绿色 | 已收录，只有根 README.md、CHANGELOG.md 和清单版本号的字节替换 | 定时任务自动核验并发布 |
| 黄色 | 其他常规代码或清单变化 | 在当前提交上提交 GitHub Approve，或评论 `/publish <完整提交 SHA>` |
| 橙色 | 首次、入口、权限、依赖、兼容性、许可、资源、敏感调用或大范围变化 | 核对来源、差异和权利，完成隔离功能、安装升级、禁用及卸载验收后，评论 `/accept <完整提交 SHA> <验收说明或链接>` |
| 红色 | 身份或安装包不匹配、检测到动态执行、可执行附件、编译失败等 | 终止，按日志排查。批准指令不能强行放行 |

使用 PR 内给出的完整提交号，评论单独成行。只有具备写入或更高权限的维护者可以批准。普通 Approve 不代替橙色验收。未撤销的维护者修改请求阻止发布。拒绝候选时关闭 PR。不要手工 squash 自动化候选或在分支上追加其他文件。

静态检查对包内文件全量比对，对变动的 Python 文件做语法、导入和敏感符号检查。风险提示可能有误报和漏报，无法证明插件行为安全。特权工作流不导入作者代码，不向插件传递凭据。主机功能验收在独立数据目录进行。

## 自动执行与恢复

1. 从官方 main 运行审核工具，重新获取作者固定标签和 ZIP。校验身份、摘要、目录树、PR 双亲及完整候选差异。重新检查每个目标分支的已发布基线。
2. 两个集成 PR 共享同一个仅更新该插件源码和登记文件的提交。分别保留 develop 和 main 的历史。合并请求绑定预期 SHA，不绕过保护规则。发布前检查源码标签属于两个分支且文件一致。
3. 从 Git 对象构建 ZIP，核验清单和商店元数据。创建官方草稿，下载实际附件逐文件验证，复查附件身份后发布。再回下载公开附件。仅通过原有商店工作流签名，发布任务使用公钥验签并确认稳定目录包含匹配的 SHA-256。
4. 分别通过 PR 回填下载链接、增量记录和发布索引。在 `docs/releases/community/<标签>.json` 保存来源、审核提交和官方附件收据。保留旧发布及其记录。独立网站部署、清理旧附件和本机安装副本按[发布收尾](../CONTRIBUTING.md#发布收尾)另行处理。
5. 工作流中断后先检查两个 PR、标签、Release 及签名目录。修正外部故障后，可在原审核 PR 上重新发送绑定该提交的批准评论。绿色可手动输入原审核 PR 编号并勾选执行。已经合入的相同源码、同名标签和已核对的草稿可以复用。发现源码、附件或分支不符时停止，不覆盖。已公开的附件不会因后续失败自动撤回。

## 离线回归

Python 3.13、Git、Node 22。以下命令使用临时 Git 仓库、测试发布服务和一次性密钥，不对外发布。

```sh
python tests/check_community.py
python tests/check_community_risk.py
python tests/check_community_publish.py
python tests/check_community_delivery.py
python tests/check_plugin_release.py
python tests/check_store_catalog.py
```

DD轨迹专项可运行 `python tests/check_community_delivery.py --tracker <验收目录> --output <新目录>`。验收目录需有 ddtracker-1.0.1.zip、ddtracker-1.0.2.zip 和含两个固定提交的 upstream 仓库。第三个版本 1.2.999 仅为本地生成的文档测试样本。Git 合入、打包、目录生成和签名验证实际执行，批准事件、网络与 GitHub 发布服务用本机替身。
