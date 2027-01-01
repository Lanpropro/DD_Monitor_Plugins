# 开发与贡献

本仓库负责插件审核和官方分发。独立插件作者在自己的 GitHub 仓库维护源码、接收反馈和发布候选版本。首次收录须人工验收，后续更新按[分级审核与发布规则](community/release-guide.md)处理。

| 我想做什么 | 从哪里开始 |
| --- | --- |
| 报告问题、提出建议 | [找到反馈入口](#提交问题与建议) |
| 第一次开发社区插件 | [官方社区插件开发示例「主播速览」](https://github.com/Lanpropro/DD_Monitor_Plugin_Template) · [打包与运行](https://github.com/Lanpropro/DD_Monitor_Plugin_Template#第一次运行) |
| 在自己的仓库维护插件 | [首次申请收录](#独立仓库投稿) · [发布后续更新](#后续更新与反馈) |
| 设计或修改插件界面 | [界面设计与控件复用](#界面设计与控件复用) |
| 修改本仓库的插件或继续已有源码投稿 | [向 develop 提交 PR](#日常开发与-pr) · [运行检查](#验证) |
| 审核和发布插件 | [审核社区插件](#审核社区插件) · [新版本发布门槛](#新版本发布门槛) · [发布收尾](#发布收尾) |

[插件开发指南](docs/development/README.md) · [插件文档中心](docs/README.md) · [独立网站仓库](https://github.com/Lanpropro/DD_Monitor_Website)

## 提交问题与建议

社区插件的功能异常和改进建议，请从[社区插件目录](community/README.md)进入作者的 Issues。先搜索是否已有相同问题，附上插件版本、本体版本、操作步骤、预期和实际结果。请先移除日志和截图中的个人信息、凭据和订阅地址。

下载、安装、更新和商店问题由官方处理。直接向本仓库投稿的插件、未列入社区目录的插件或作者仓库无法访问时，也请使用[官方 Issue 表单](https://github.com/Lanpropro/DD_Monitor_Plugins/issues/new/choose)。

- **问题反馈**：选择相关插件，说明问题及复现情况，可附截图或视频；自动添加 `bug`、`待确认`。
- **功能与优化建议**：说明涉及的插件、使用场景、当前不便和希望的改进，自动添加 `enhancement`、`待确认`。
- **使用帮助咨询**：描述涉及的插件、使用疑问及已尝试的方法，自动添加 `question`、`待确认`。

<details>
<summary>官方 Issue 标签与处理状态</summary>

问题反馈中的“复现情况”由提交者选择“稳定复现”“偶发”或“尚不确定”；提交或编辑 Issue 后自动同步 `复现：稳定`、`复现：偶发` 或 `复现：不确定` 标签。这是提交者自述，不代表维护者已复现。工作流会创建所需标签；旧 Issue 未填写该字段时不会推断分类。

表单位于 `.github/ISSUE_TEMPLATE/`，合入默认分支 `main` 后生效。仍可提交空白 Issue；空白提交不会自动获得表单类型或“待确认”标签。类型标签用于分类，不代表维护者已确认根因。维护者按进度使用 `待复现`、`处理中`、`待验收`、`已完成` 或 `暂缓`，同一问题通常保留一个当前状态。关闭 Issue 不自动等于修复；`已完成` 也不表示已发布，发布情况以版本说明为准。

</details>

## 界面设计与控件复用

独立投稿和本仓库的界面 PR 都可以参考本体的三份文档。

| 我想做什么 | 参考 |
| --- | --- |
| 设计主播列表、通知或批量操作 | [界面设计与正反例](https://github.com/Lanpropro/DD_Monitor_CE/blob/0f4651bb442b1723859f27204d1ff775c328a868/docs/features/interface-design.md)。优先用头像和昵称标明主播，常用动作可单用图标，关键操作配短文字 |
| 选择控件和动效 | [Qt 控件截图与动效图鉴](https://github.com/Lanpropro/DD_Monitor_CE/blob/0f4651bb442b1723859f27204d1ff775c328a868/docs/development/ui-gallery.md)。对照实物和慢放演示，区分本体控件与设计试样 |
| 接入头像、选项与提交验收 | [本体与插件界面贡献指南](https://github.com/Lanpropro/DD_Monitor_CE/blob/0f4651bb442b1723859f27204d1ff775c328a868/docs/development/ui-contribution.md)。核对最低宿主版本，参考头像缓存、缺图占位和 PR 说明示例 |

本体源码已包含控件库和动效实验室。插件按目标宿主版本从 `ddm.ui` 复用公开控件，无需从安装包提取或把开发工具打进插件 ZIP。

## 独立仓库投稿

首次投稿只需在本仓库提交一次收录申请。以插件 `my_plugin` 的首版 `1.0` 为例。

### 准备作者仓库

想在示例基础上开发，可以先看[从示例改出自己的功能](https://github.com/Lanpropro/DD_Monitor_Plugin_Template/blob/main/CONTRIBUTING.md#从示例改出自己的功能)，了解哪些代码可以复用、哪些示例数据和权限需要移除。使用 AI 辅助开发时，可参考模板的 [AGENTS.md](https://github.com/Lanpropro/DD_Monitor_Plugin_Template/blob/main/AGENTS.md)。

1. [从模板创建个人公开仓库](https://github.com/Lanpropro/DD_Monitor_Plugin_Template/generate)，启用 Issues 和 Actions。已有仓库可对照[示例仓库](https://github.com/Lanpropro/DD_Monitor_Plugin_Template)整理文件。README 写明使用入口、数据位置、验收方法和作者仓库的 Issues 链接。
2. 在 `plugin.json` 填写固定的 `id`、名称、简介、版本和最低本体版本。`author` 填仓库所有者的 GitHub 用户名。用 `permissions`、`dependencies`、`host_capabilities` 三个数组声明权限、依赖和所需宿主能力，无对应项时填 `[]`。
3. 更新 `CHANGELOG.md`，保留许可及第三方声明，完成测试并提交。按模板推送标签，在作者仓库确认能看到公开的稳定版 Release 和候选 ZIP。草稿和预览版不参与收录。

| 核对项 | 示例或要求 |
| --- | --- |
| 清单与标签 | `id` 为 `my_plugin`，`version` 为 `1.0`，标签为 `v1.0`。版本由一至四段数字组成。 |
| 最低本体 | `min_app_version` 填能安装并加载插件的最低 [CE 公开稳定版](https://github.com/Lanpropro/DD_Monitor_CE/releases)，按发布标签实测。同版本号的开发分支可能已增加接口。 |
| Release 附件 | 只上传一个 ZIP，文件名为 `my_plugin-1.0.zip`，包内只有一层根目录 `my_plugin/`。 |
| 必需文件 | 作者仓库根目录的 `plugin.py`、`plugin.json`、`README.md`、`CHANGELOG.md`、`LICENSE`、`NOTICE.md`。 |
| 可选内容 | `icon.png`、`src/` 和 `assets/`。打包文件须与标签源码逐字节一致，最多 256 个文件，ZIP 和解压后文件总量各不超过 100 MiB。 |

### 申请与验收

1. 用仓库所有者账号[申请收录](https://github.com/Lanpropro/DD_Monitor_Plugins/issues/new?template=4-community.yml)，保留标题前缀 `[社区插件]`。填写仓库地址和申请版本，说明测试环境、入口、操作步骤、预期、实测结果与已知限制，勾选维护与分发确认。
2. 新建或编辑开放的申请会触发检查。地址或版本填写有误时，查看申请下的提示并编辑原申请。通过后，在关联的草稿 PR 跟进审核，无需再手动提交相同源码。
3. 官方按固定提交和候选包验收。首次审核期间需要改代码或重新打包时，请递增版本，在原仓库发布新稳定版，保留旧标签和附件。已有开放的机器人首次审核单时无需重复申请，系统将跟踪新版本并重新发起人工验收。

### 后续更新与反馈

- **作者**在自己的 Issues 跟进反馈。修复后更新 `plugin.json` 和 `CHANGELOG.md`，例如将版本改为 `1.1`，推送 `v1.1` 并确认最新公开稳定版附有 `my_plugin-1.1.zip`。已收录的插件无需重新申请。
- **官方**每天北京时间 **12:00 和 00:00** 检查已登记且开启更新检查的仓库。发现更高的稳定版本后，核验候选包并创建新的审核草稿。同一版本不会重复开 PR，已有待审版本时先处理原 PR。
- **正式版可下载后**，作者在相关 Issue 回复修复版本和官方 Release 链接。作者仓库中的历史版本由作者自行管理。

## 审核社区插件

官方按[分级审核与发布指南](community/release-guide.md)核对固定提交和候选包。所有候选都要通过最低版 CE 兼容检查。绿色更新可自动发布。黄色更新中，L1 需要维护者批准，L2 还要通过同一隔离宿主的禁用、重新启用和卸载回归，通过后自动合并并发布。橙色需要与当前提交绑定的人工验收证据，红色阻止发布。手动批准不能跳过必需检查。自动发布关闭时请按以下人工流程处理。早期候选也沿用人工流程。

1. [社区审核工作流](.github/workflows/community-review.yml)核对仓库身份、清单、标签源码和 ZIP，以 `develop` 为目标生成草稿 PR。检查 `community/<ID>.json` 中的作者仓库、反馈入口、固定提交和 SHA-256。已有投稿转为独立维护须先取得作者同意。
2. 人工审查源码差异、许可、权限、依赖与最低本体版本。在隔离环境按申请步骤验证功能，检查安装、升级、禁用、卸载和退出行为。分别记录作者自测、自动检查和维护者人工验收的结果。
3. 每项验收通过后，在同一 PR 的 `docs/changes/<ID>.md` 追加证据。核对源码快照、登记信息及发布说明后合入 `develop`。按[新版本发布门槛](#新版本发布门槛)集成到 `main` 并发布，首次发布时把 README 中的「待发布」换为正式下载链接。

手动重试或暂停更新检查见[社区维护说明](community/README.md#维护者审核)。社区更新扫描与[商店静态目录](#商店静态目录)刷新是两项独立任务，作者仓库的 Release 不会直接上架。

## 分支与目录

| 分支 | 用途 |
| --- | --- |
| `main` | 从 `develop` 接收经过整体验证、准备发布的改动 |
| `develop` | 汇总插件和日常维护，进行整体验证 |
| `function/<名称>` | 从 `develop` 创建的一项功能或修复 |
| `release/<插件及版本>` | 保留已有发布标签对应的源码基线 |
| `archive/<名称>` | 保留旧方案和整理前的提交历史 |

- `plugins/<ID>/`：插件实现、清单、资源与插件 README。
- 网站内容、前端依赖与网站测试已迁出；入口和迁移说明见 [WEBSITE.md](WEBSITE.md)。
- `tools/`、其他 `tests/`：打包工具与专项检查。
- `dist/`、`node_modules/`、`work/`、网站构建输出：本机产物，遵循 Git 忽略规则。
- 发布说明集中在 [docs/releases/](docs/releases/README.md)，已完成的实施计划放入 [docs/archive/](docs/archive/README.md)；具体分类与保留原则见[仓库目录说明](docs/repository-layout.md)。

已集成的功能快照无需重复合并；判断分支状态时核对实际提交与 PR。插件独立管理版本，不沿用软件本体版本号。2026-10-31 的具体分支整理记录见[历史归档](docs/archive/plugin-repository-organization-202610.md)。

## 日常开发与 PR

直接向本仓库贡献源码时，请使用 [PR 模板](.github/PULL_REQUEST_TEMPLATE.md)，目标分支为 `develop`。已有源码投稿可继续沿用此方式，反馈仍由本仓库的 Issues 接收。

- **来源与维护**。提供插件 ID、版本、作者、源码、许可证、第三方声明和反馈入口。
- **运行条件**。列出最低本体版本、宿主接口、权限、运行时依赖、网络访问、本地读写及退出清理行为。
- **验收材料**。附测试结果、未覆盖范围、人工验收步骤和预期表现。候选 ZIP 注明下载地址、对应源码提交、大小和 SHA-256。ZIP 用于复核，仍需提交源码。

[基础 CI](.github/workflows/plugin-contribution-check.yml)检查贡献文档、发布校验工具、社区收录、商店目录、源码编译和差异。实际插件功能仍需专项测试和人工验收。

开始前确认目录、分支和未提交文件。工作区未归类清楚时，不切换分支或拉取合并。

```powershell
git status --short --branch
git switch develop
git pull --ff-only origin develop
git switch -c function/domestic-quality-fix
```

1. 插件按任务分别开发，补充相关测试；每次单项验收通过后，立即在 [docs/changes/](docs/changes/README.md) 对应插件文件追加更新内容、验收证据、提交或 PR、集成状态及发布注意，随该项改动提交，不等发布时回忆汇总。网站改动在独立网站仓库完成。
2. 维护者的小型文档或注释修改可以直接在 `develop` 验证、提交，不强制创建 PR 或 Draft PR。
3. 功能、修复和外部贡献通过 PR 合入 `develop`。未完成时可使用 Draft PR，完成后使用普通 PR。
4. PR 写明目的、修改范围、验证命令与结果、软件接口依赖和已知限制。界面修改提供截图或复现步骤。
5. 准备发布时，整体验证 `develop`，再通过 PR 合入 `main`。已有面向 `main` 的 PR 先核对依赖与差异，再决定是否调整目标。

```powershell
git add -p
# 新文件明确指定路径；不要整体暂存本机配置与产物。
git diff --cached
git diff --cached --check
git commit -m "fix(domestic): preserve selected quality"
```

## 尝试与提交整理

- 开发中可以多次 commit 保存进度。功能完成后通常用 Squash and merge，将最终成果汇总为一个清晰的提交。
- 完全放弃的尝试可关闭 PR、删除对应功能分支；先确认没有待保留的未提交文件或 worktree。
- 未推送的个人功能分支可整理历史；已推送但未合并时，先确认无人基于它开发并保留备份，再使用 `--force-with-lease` 更新。
- 已进入 `main` 或 `develop` 的历史保留；撤销使用 `git revert`，不强推这两个共享分支。
- 历史快照整理前保留原提交引用或 bundle，核对最终代码树一致，并保留贡献者和来源记录。

## 验证

贡献指南与本地链接检查不需要软件宿主或网络：

```powershell
python tests/check_contributing.py
git diff --check
```

网站构建与回归检查在独立网站仓库执行，使用方式见 [WEBSITE.md](WEBSITE.md)。仅修改文档无需构建网站。修改社区收录流程时运行 `python tests/check_community.py`，涉及发布校验或商店目录时分别运行 `python tests/check_plugin_release.py` 和 `python tests/check_store_catalog.py`，后者需要 Node.js 22 或更高版本。

插件按改动执行相关专项检查。例如虎牙画质与授权的离线替身测试：

```powershell
$env:DDM_NO_SAVE = '1'
$env:QT_QPA_PLATFORM = 'offscreen'
python tests/check_huya_high_resolution.py --host ../DD_Monitor_CE
python tests/check_huya_playback_auth.py --host ../DD_Monitor_CE
python tests/check_platform_logo_settings.py --host ../DD_Monitor_CE
python tests/check_domestic_share_links.py --host ../DD_Monitor_CE
python -m compileall -q plugins tests tools
```

测试使用替身账号和请求数据，不读取真实 Cookie、不自动发送弹幕。真实直播、登录、播放与打包验证单独说明条件和结果；未执行或失败的项目明确记录。

## 版本、打包与网站发布

### 新版本发布门槛

1. 社区插件先通过[分级审核](community/release-guide.md)，其他插件先完成源码审查和人工验收。将实际发布源码集成到 `develop`、`main`，再在该源码上创建插件标签，例如 `proxy-control-v1.1`。不以未合入功能分支的标签直接公开发布。
2. 同步远端分支与标签，在仓库根目录从标签内的 Git 原始文件生成正式包并验证；日常候选仍可使用原构建工具：

   ```powershell
   git fetch origin main develop --tags
   python tools/verify_plugin_release.py --plugin proxy_control --tag proxy-control-v1.1 --archive dist/proxy_control-1.1.zip --build
   ```

   输出路径须不存在。检查器核对标签提交是 `origin/develop` 和 `origin/main` 的祖先、清单与标签/文件名一致，以及 ZIP 每个文件与标签源码逐字节一致（含 LICENSE/NOTICE），拒绝多余文件、重复文件或超过安装限制的包。`--build` 直接读取 Git 对象，避免本机未提交内容或 CRLF 转换混入正式包；对已有包省略 `--build`。输出包含源码 SHA、大小及 ZIP SHA256。
3. 在官方仓库创建**草稿 Release**，上传已核验 ZIP 和对应说明；需要兼容旧本体时同步维护 `plugin-catalog.json`。在 Actions 选择 `main` 分支，手动运行 [Verify and publish plugin draft](.github/workflows/publish-plugin.yml)，填写插件 ID 和标签。它会重新下载草稿中的实际 ZIP，校验通过后才公开；候选失败保持草稿。
4. 公开后按[发布收尾](#发布收尾)验收下载、同步本机正式产物，并归档和下架被替代的旧 Release。不要在网页绕过工作流直接公开，也不要覆盖既有正式附件。GitHub 管理员仍能绕过工作流，这不是仓库权限的硬性限制。

### 商店静态目录

[Refresh signed store catalog](.github/workflows/store-catalog.yml) 只采集本仓库公开的 Release。社区插件通过分级审核并由官方发布后，才会进入相应通道。作者仓库、审核草稿、旧组合兼容包和历史汇总附件都不会直接进入目录。投稿审核与扫描时间保持独立。

- 发布任务从 `main` 启动。利用 [workflow_run](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#workflow_run) 在受检发布任务成功后重新查询公开附件，无需接收上游产物。公开发布、转正、编辑、撤回、删除也触发更新。每天 UTC 02:43 刷新签名。需要立即补发时，从 `main` 手动运行目录工作流。
- [构建脚本](tools/store_catalog.py) 逐页选择每个插件的最高正式版及预览版，核对官方地址、大小、SHA-256、清单和增量附件，仅读取 ZIP 内的数据。[签名工具](tools/sign_store_catalog.mjs) 使用专用 Actions Secret `DDM_STORE_ED25519_SEED`，值为 32 字节 Ed25519 种子的标准 Base64。密钥轮换前先协调本体和官网固定公钥。密钥不匹配、缺少正式包、附件核验失败或单份目录超过 4 MiB 时终止，保留已发布目录。
- 独立数据分支 `store-catalog` 仅更新 `catalog/stable.json` 和 `catalog/preview.json`。后者含正式版以便兼容回退。两份目录的 `generated_at` 是同一 Unix 秒时间戳，有效期 14 天。外层 `payload` 和 `signature` 均使用标准 Base64，签名对象为原始 UTF-8 JSON 字节。官网定时镜像签名文件，下载仍使用官方 Release。
- 上线前运行 `python tests/check_store_catalog.py`，需要 Node.js 22 或更高版本。首次部署后核对数据分支两个通道、官网镜像和本体显示的版本及下载校验值，再下架旧版。

### 发布收尾

由本次发布执行者在同一发布任务内完成。Actions 公开草稿后，在运行摘要查看收尾清单。

社区插件另需核对登记的作者仓库、固定提交和许可证，保留发布正文中的项目与反馈入口。收尾时更新社区插件的正式下载链接，通知作者将修复版本和官方链接回填相关 Issue。

1. **验收新版下载**。回下载 GitHub 公开 ZIP，与标签清单、附件大小和 SHA-256 核对。同步官网后，从官网实际下载并核对同一个包。用正式本体刷新插件商店，确认该 ID 显示新版并可通过商店下载校验。记录验证的本体版本、公开下载链接和 SHA-256，更新发布说明及增量记录。任何入口未通过时，保留旧 Release 并记录待完成项。
2. **同步本机正式产物**。将核验过的公开 ZIP 放入宿主工作区的 `results/plugins/`，核对目录中的文件名、包内版本和 SHA-256。每个插件 ID 在此目录只留最新正式 ZIP。旧 ZIP 在同内容归档已确认后移出交付目录，归档放在 `work/release-backups/`。[本机工作区维护](https://github.com/Lanpropro/DD_Monitor_CE/blob/develop/docs/development/workspace-maintenance.md#results-写入与发布收尾)
3. **归档被替代的旧版**。只处理同一个插件 ID 下已被本次新版替代的 Release。读取 GitHub 上最后一版正文，保留原文至 `docs/releases/RELEASE-<标签>.md`，更新[发布记录](docs/releases/README.md#替代版本的核验归档)和 `sources.json`。登记 Release ID、标题及更新时间、源码标签与提交、替代版本，以及各附件的原名、大小和 SHA-256。原始 Release JSON 和全部上传附件备份到宿主的 `work/release-backups/<批次>/<旧标签>/` 并校验。归档提交通过检查并同步到 `develop`、`main`。
4. **切换下载入口与镜像回退**。官网列表、详情页和商店应指向新版，文件名、版本、大小和 SHA-256 必须对应。检查官网仓库的 `docs/data/ctfile-mirrors.json` 和 `docs/public/ctfile-manifest.json`。城通新版尚未回读核验时，先使用新版 GitHub 附件。镜像就绪后，核对新版文件映射及其 GitHub 备用地址。撤下旧映射前后都要检查线上清单和实际下载，避免让旧版文件名返回新版内容。仍依赖旧版附件的入口未切换时，保留旧版并记录待办。
5. **删除旧 Release 并核验**。确认旧正文和附件与备份一致、官网和商店已使用新版、旧附件没有其他仍在使用的下载入口后，仅删除旧 Release 及上传附件，保留 Git 标签和源码提交。复核旧发布页和附件已下架、标签仍可查看、新版仍可下载。首发没有旧版时，完成前两项即收尾。

### 版本与发布记录

已发布的历史版本保留原标签和来源记录，不替换附件。

- 插件版本以各自的 `plugins/<ID>/plugin.json` 为准。发布前核对清单、README、发布说明、标签源码和安装包是否对应。
- 从 [插件增量记录](docs/changes/README.md) 汇总本次实际包含且已验收的条目，并核对上次公开标签之后的源码差异；正式发布后归入各插件记录的已发布段，更新基线，未包含的条目保留待发布。
- 新增发布说明放入 `docs/releases/`，同步更新该目录索引；公开版本与 GitHub Releases 正文对齐并标注来源，历史说明保留原始内容，不随新版本改写。
- 版本标签对应的源码清单必须与公开附件一致；不能只改版本号来认定与发布包一致。
- 日常候选先明确暂存并提交文件，确认工作树和暂存区无改动，再运行 `python tools/build_plugins.py`。它用 Git 跟踪清单选择路径，ZIP 内容读取工作树文件；包结构及源码一致性检查使用 `python tests/check_packages.py --host ../DD_Monitor_CE`。正式包按上述发布门槛从标签 Git 对象生成并核验。
- 网站下载数据与 SHA256 在独立网站仓库维护，来自已发布附件；本机重新打包的哈希不能替代公开附件哈希。
- 提交源码、推送分支、发布插件 ZIP 与部署网站是不同动作。发布或部署前准备可审阅的产物、版本和验证结果，再按维护者授权执行。

### 发布完成与本机同步

- 发布批次在待验收源码中提交该插件的 `plugin.json` 版本。发布前核对版本提交已进入 `origin/develop` 和 `origin/main`，再对照标签、待发布 ZIP 的清单和发布说明。各插件独立定版，其他插件沿用各自版本。
- 发布后由同一执行者重新获取远端分支和标签，核对该 ID 在 `origin/develop`、`origin/main`、发布标签和公开 ZIP 中的版本与来源，并记录正式附件 SHA-256。日常插件源码目录和宿主中的安装副本分别核对实际路径、版本与来源。正在验收的版本、已指定的测试包或有未提交改动的工作区保持可用，记录其版本差异和去向。只对确认用于日常开发或正式验收的入口执行同步，并在宿主确认实际载入版本后登记结果。
- 本机候选包输出到插件仓库的 `dist/` 或宿主的 `work/test-artifacts/<任务>/`。宿主的 `results/plugins/` 每个 ID 只放最新正式 ZIP。核对公开附件 SHA-256 后再放入。移动旧测试包时记录原路径、现路径与校验值，便于继续验收和恢复。[本机工作区维护](https://github.com/Lanpropro/DD_Monitor_CE/blob/develop/docs/development/workspace-maintenance.md#results-写入与发布收尾)
