"""Contribution workflow and local documentation links; standard library only."""
import ast
from pathlib import Path
import hashlib
import json
import re
import textwrap
import unittest


ROOT = Path(__file__).resolve().parents[1]


class ContributionGuideTests(unittest.TestCase):
    def test_platform_release_archives_keep_versioned_mirror_fallbacks(self):
        directory = ROOT / 'docs/releases'
        entries = json.loads((directory / 'sources.json').read_text(encoding='utf-8'))['entries']
        by_tag = {entry['tag']: entry for entry in entries}
        for platform, previous, version in (
                ('douyin', '1.1', '1.1.1'), ('huya', '1.0', '1.0.1'), ('douyu', '1.0', '1.0.1'),
                ('twitch', '1.0', '1.0.1'), ('youtube', '1.1', '1.1.1'), ('chzzk', '1.0', '1.1')):
            with self.subTest(platform=platform):
                prior = by_tag[f'{platform}-live-v{previous}']
                current = by_tag[f'{platform}-live-v{version}']
                self.assertEqual(prior['status'], 'archived_verified')
                self.assertTrue(prior['release_retained'])
                self.assertEqual(prior['superseded_by'], current['tag'])
                self.assertIn(current['status'], ('online', 'archived_verified'))
                self.assertEqual(current['source_commit'], current['base_commit'])
                changes = (ROOT / f'docs/changes/{platform}_live.md').read_text(encoding='utf-8')
                self.assertIn(f'https://ddmonitor.top/dl/{platform}_live-{version}.zip', changes)
                self.assertIn(current['assets'][0]['url'], changes)
                for entry, number in ((prior, previous), (current, version)):
                    asset, = entry['assets']
                    name = f'{platform}_live-{number}.zip'
                    self.assertEqual(asset['name'], name)
                    self.assertTrue(asset['url'].endswith(f"/download/{entry['tag']}/{name}"))
                    self.assertRegex(asset['sha256'], r'^[0-9a-f]{64}$')

    def test_youtube_112_replaces_the_111_download(self):
        directory = ROOT / 'docs/releases'
        entries = json.loads((directory / 'sources.json').read_text(encoding='utf-8'))['entries']
        by_tag = {entry['tag']: entry for entry in entries}
        old = by_tag['youtube-live-v1.1.1']
        new = by_tag['youtube-live-v1.1.2']
        self.assertEqual(old['status'], 'archived_verified')
        self.assertEqual(old['superseded_by'], new['tag'])
        self.assertIn(new['status'], ('online', 'archived_verified'))
        for entry in (old, new):
            notes = (directory / entry['file']).read_bytes().replace(b'\r\n', b'\n')
            self.assertEqual(hashlib.sha256(notes).hexdigest(), entry['sha256'])
        changes = (ROOT / 'docs/changes/youtube_live.md').read_text(encoding='utf-8')
        self.assertIn(new['assets'][0]['sha256'], changes)
        self.assertNotIn('](' + old['assets'][0]['url'] + ')', changes)
        self.assertNotIn('](https://ddmonitor.top/dl/youtube_live-1.1.1.zip)', changes)

    def test_twitch_102_replaces_the_101_download(self):
        directory = ROOT / 'docs/releases'
        entries = json.loads((directory / 'sources.json').read_text(encoding='utf-8'))['entries']
        by_tag = {entry['tag']: entry for entry in entries}
        old, new = by_tag['twitch-live-v1.0.1'], by_tag['twitch-live-v1.0.2']
        self.assertEqual(old['status'], 'archived_verified')
        self.assertEqual(old['superseded_by'], new['tag'])
        self.assertIn(new['status'], ('online', 'archived_verified'))
        row, = [line for line in (directory / 'README.md').read_text(encoding='utf-8').splitlines()
                if '/tree/twitch-live-v1.0.1)' in line]
        self.assertIn(old['file'], row)
        self.assertIn(new['file'], row)
        changes = (ROOT / 'docs/changes/twitch_live.md').read_text(encoding='utf-8')
        self.assertIn(new['assets'][0]['sha256'], changes)
        self.assertNotIn('](' + old['assets'][0]['url'] + ')', changes)
        self.assertNotIn('](https://ddmonitor.top/dl/twitch_live-1.0.1.zip)', changes)

    def test_platform_release_notes_cover_the_six_independent_packages(self):
        directory = ROOT / 'docs/releases'
        entries = json.loads((directory / 'sources.json').read_text(encoding='utf-8'))['entries']
        by_tag = {entry['tag']: entry for entry in entries}
        for platform, version, detail in (
                ('douyin', '1.1.1', '草稿'), ('huya', '1.0.1', '画质'),
                ('douyu', '1.0.1', '礼物'), ('twitch', '1.0.1', '关注'),
                ('youtube', '1.1.1', '手动关闭'), ('chzzk', '1.1', '只读')):
            with self.subTest(platform=platform):
                tag = f'{platform}-live-v{version}'
                entry = by_tag[tag]
                notes = (directory / entry['file']).read_text(encoding='utf-8')
                self.assertEqual(entry['file'], f'RELEASE-{tag}.md')
                self.assertIn(f'{platform}_live-{version}.zip', notes)
                self.assertIn('/commit/' + entry['base_commit'], notes)
                self.assertIn(detail, notes)

    def test_match_sync_22_and_iptv_11_archives_preserve_their_replacements(self):
        directory = ROOT / 'docs/releases'
        entries = json.loads((directory / 'sources.json').read_text(encoding='utf-8'))['entries']
        releases = {entry['tag']: entry for entry in entries}
        index = (directory / 'README.md').read_text(encoding='utf-8')
        online, archived = index.split('## 替代版本的核验归档', 1)
        for old_tag, new_tag, asset in (
                ('match-sync-v2.2', 'match-sync-v2.2.1', 'match_sync-2.2.zip'),
                ('match-sync-v2.2.1', 'match-sync-v2.2.2', 'match_sync-2.2.1.zip'),
                ('m3u-live-v1.1', 'm3u-live-v1.2', 'm3u_live-1.1.zip')):
            with self.subTest(tag=old_tag):
                old, new = releases[old_tag], releases[new_tag]
                self.assertEqual(old['status'], 'archived_verified')
                self.assertEqual(old['superseded_by'], new_tag)
                self.assertIn(new['status'], ('online', 'archived_verified'))
                self.assertEqual([item['name'] for item in old['assets']], [asset])
                self.assertNotIn(old['file'], online)
                row, = [line for line in archived.splitlines() if f'/tree/{old_tag})' in line]
                self.assertIn(f']({old["file"]})', row)
                self.assertIn(f']({new["file"]})', row)

    def test_platform_1_0_archives_preserve_the_published_replacements(self):
        directory = ROOT / 'docs/releases'
        entries = json.loads((directory / 'sources.json').read_text(encoding='utf-8'))['entries']
        releases = {entry['tag']: entry for entry in entries}
        index = (directory / 'README.md').read_text(encoding='utf-8')
        online, archived = index.split('## 替代版本的核验归档', 1)
        for plugin_id in ('qie_live', 'tencent_video_live', 'douyin_live'):
            with self.subTest(plugin=plugin_id):
                tag = plugin_id.replace('_', '-')
                old = releases[f'{tag}-v1.0']
                new = releases[f'{tag}-v1.1']
                self.assertEqual(old['status'], 'archived_verified')
                self.assertEqual(old['superseded_by'], new['tag'])
                self.assertIn(new['status'], ('online', 'archived_verified'))
                self.assertEqual([asset['name'] for asset in old['assets']], [f'{plugin_id}-1.0.zip'])
                self.assertNotIn(old['file'], online)
                row, = [line for line in archived.splitlines() if f'/tree/{old["tag"]})' in line]
                self.assertIn(f']({old["file"]})', row)
                self.assertIn(f']({new["file"]})', row)

    def test_live_translate_1_0_archive_preserves_source_and_replacement(self):
        directory = ROOT / 'docs/releases'
        entries = json.loads((directory / 'sources.json').read_text(encoding='utf-8'))['entries']
        old = next(entry for entry in entries if entry['tag'] == 'live-translate-v1.0')
        self.assertEqual(old['status'], 'archived_verified')
        self.assertEqual(old['superseded_by'], 'live-translate-v1.1')
        self.assertEqual(old['source_commit'], 'ca971a92ede914674f08a1ed52d1732401a200be')
        asset, = old['assets']
        self.assertEqual(asset['sha256'], '1b8bf3d5d976bae00d9d3d20a25f4d958e5d5da5bf8be984ead4b93be1ef8dab')
        changes = (ROOT / 'docs/changes/live_translate.md').read_text(encoding='utf-8')
        self.assertNotIn(old['release_url'], changes)
        self.assertIn('/tree/live-translate-v1.0)', changes)

    def test_match_sync_2_0_3_archive_preserves_source_and_replacement(self):
        releases = ROOT / 'docs/releases'
        entries = json.loads((releases / 'sources.json').read_text(encoding='utf-8'))['entries']
        old = next(entry for entry in entries if entry['tag'] == 'match-sync-v2.0.3')
        self.assertEqual(old['status'], 'archived_verified')
        self.assertEqual(old['release_updated_at'], '2026-11-27T10:37:24Z')
        self.assertEqual(old['source_commit'], '1c72430d47fd19050af5cbf1c2925953e31c1677')
        self.assertEqual(old['superseded_by'], 'match-sync-v2.1')
        asset, = old['assets']
        self.assertEqual(asset['name'], 'match_sync-2.0.3.zip')
        self.assertEqual(asset['sha256'], 'c9cf9f6d35117003fa25c1f6c28387e5a041cfbd80b961c747f0c6117ecb52a3')
        index = (releases / 'README.md').read_text(encoding='utf-8')
        online, archived = index.split('## 替代版本的核验归档', 1)
        prior = next(entry for entry in entries if entry['tag'] == 'match-sync-v2.1')
        self.assertEqual(prior['status'], 'archived_verified')
        self.assertEqual(prior['superseded_by'], 'match-sync-v2.2')
        self.assertEqual(prior['source_commit'], '04883ad4caba7140921572b2f5a70319b4b7c62e')
        self.assertEqual(prior['assets'][0]['sha256'], '47eea47377ddd9c7d42b8eeed31740e3a914c7dea1ff8d35d5fc20662c1eb73f')
        self.assertNotIn(prior['file'], online)
        self.assertIn('/tree/match-sync-v2.1', archived)
        prior_row, = [line for line in archived.splitlines() if '/tree/match-sync-v2.1)' in line]
        self.assertIn('](RELEASE-match-sync-v2.2.md)', prior_row)
        self.assertNotIn(old['file'], online)
        self.assertNotIn('RELEASE-match-sync-v1.7.0.md', online)
        self.assertIn('/tree/match-sync-v2.0.3', archived)
        changes = (ROOT / 'docs/changes/match_sync.md').read_text(encoding='utf-8')
        self.assertNotIn(old['release_url'], changes)
        change_index = (ROOT / 'docs/changes/README.md').read_text(encoding='utf-8')
        match_row = next(line for line in change_index.splitlines() if '](match_sync.md)' in line)
        self.assertIn('/releases/tag/match-sync-v', match_row)
        self.assertNotIn(old['release_url'], match_row)

    def test_m3u_live_1_0_archive_preserves_source_and_replacement(self):
        directory = ROOT / 'docs/releases'
        entries = json.loads((directory / 'sources.json').read_text(encoding='utf-8'))['entries']
        releases = {entry['tag']: entry for entry in entries}
        old = releases['m3u-live-v1.0']
        new = releases['m3u-live-v1.1']
        self.assertEqual(old['status'], 'archived_verified')
        self.assertEqual(old['superseded_by'], new['tag'])
        self.assertIn(new['status'], ('online', 'archived_verified'))
        self.assertEqual([asset['name'] for asset in old['assets']], ['m3u_live-1.0.zip'])
        index = (directory / 'README.md').read_text(encoding='utf-8')
        archive = index.split('## 替代版本的核验归档', 1)[1]
        row, = [line for line in archive.splitlines() if '/tree/m3u-live-v1.0)' in line]
        self.assertIn(f']({old["file"]})', row)
        self.assertIn(f']({new["file"]})', row)

    def test_youtube_1_0_archive_preserves_source_and_replacement(self):
        entries = json.loads((ROOT / 'docs/releases/sources.json').read_text(encoding='utf-8'))['entries']
        old = next(entry for entry in entries if entry['tag'] == 'youtube-live-v1.0')
        self.assertEqual(old['status'], 'archived_verified')
        self.assertEqual(old['source_commit'], 'a7c9316134a0e85f36bcbcdf2d05d0ced4b48cc0')
        self.assertEqual(old['superseded_by'], 'youtube-live-v1.1')
        asset, = old['assets']
        self.assertEqual(asset['name'], 'youtube_live-1.0.zip')
        self.assertEqual(asset['sha256'], 'cd81a1b67aabb44286dcd8e13e45cb4114c3da674cfd20210c15c0d9037e115d')
        changes = (ROOT / 'docs/changes/youtube_live.md').read_text(encoding='utf-8')
        self.assertIn('(../releases/RELEASE-youtube-live-v1.0.md)', changes)
        self.assertNotIn(asset['url'], changes)

    def test_domestic_1_5_archive_preserves_source_and_replacement(self):
        entries = json.loads((ROOT / 'docs/releases/sources.json').read_text(encoding='utf-8'))['entries']
        old = next(entry for entry in entries if entry['tag'] == 'domestic-live-v1.5')
        new = next(entry for entry in entries if entry['tag'] == old['superseded_by'])
        self.assertEqual(old['status'], 'archived_verified')
        self.assertEqual(old['release_id'], 428193547)
        self.assertEqual(old['source_commit'], '0038e5b0490c43ad54b6d56c7e5f01c5fb52416b')
        self.assertEqual({asset['name'] for asset in old['assets']},
                         {'domestic_live-1.5.zip', 'plugin-catalog.json'})
        self.assertEqual(new['tag'], 'domestic-live-v2.0')
        self.assertIn(new['status'], ('online', 'archived_verified'))
        self.assertEqual(new['source_commit'], '50f21ece8ebc7b6b4b7e462ad55cad20e2e7c47d')
        index = (ROOT / 'docs/releases/README.md').read_text(encoding='utf-8')
        online = index.split('## 当前在线发布说明', 1)[1].split('## 替代版本的核验归档', 1)[0]
        self.assertIn('RELEASE-domestic-live-v2.0.md', online)
        self.assertNotIn('RELEASE-domestic-live-v1.5.md', online)

    def test_accepted_douyu_quality_change_records_scope_and_source(self):
        current = (ROOT / 'docs/changes/domestic_live.md').read_text(encoding='utf-8')
        self.assertIn('(../archive/domestic-live-v2.0-development.md)', current)
        source = (ROOT / 'docs/archive/domestic-live-v2.0-development.md').read_text(encoding='utf-8')
        for text in ('2026-11-02', '清晰度验收通过', '9f533b6', 'ba058ef',
                     '尚未合入 develop', 'BUG-071 仍待定位'):
            self.assertIn(text, source)

    def test_bili_live_1_1_archive_points_to_builtin_host(self):
        tag = 'bili-live-v1.1'
        url = f'https://github.com/Lanpropro/DD_Monitor_Plugins/releases/tag/{tag}'
        readme = (ROOT / 'README.md').read_text(encoding='utf-8')
        changes = (ROOT / 'docs/changes/bili_live.md').read_text(encoding='utf-8')
        self.assertNotIn(url, readme)
        self.assertIn('[本体内置](https://github.com/Lanpropro/DD_Monitor_CE/releases/tag/v0.9.1)', readme)
        self.assertIn('[@reon-nynes](https://github.com/reon-nynes)', readme)
        self.assertIn('](plugins/bili_watchlater/README.md)', readme)
        self.assertIn('## 已发布 v1.1（2026-11-05）', changes)
        self.assertIn('https://github.com/Lanpropro/DD_Monitor_Plugins/tree/bili-live-v1.1', changes)
        entries = json.loads((ROOT / 'docs/releases/sources.json').read_text(encoding='utf-8'))['entries']
        entry = next(item for item in entries if item['tag'] == tag)
        self.assertEqual(entry['status'], 'archived_verified')
        self.assertEqual(entry['release_url'], url)
        self.assertEqual(entry['superseded_by_url'], 'https://github.com/Lanpropro/DD_Monitor_CE/releases/tag/v0.9.1')
        self.assertEqual(entry['plugin_author'], 'reon-nynes')
        self.assertEqual({asset['name'] for asset in entry['assets']},
                         {'bili_live-1.1.zip', 'plugin-catalog.json'})
        self.assertTrue(entry['last_edit_verified'])

    def test_workflow_and_validation_commands(self):
        source = (ROOT / 'CONTRIBUTING.md').read_text(encoding='utf-8')
        for text in ('`main`', '`develop`', 'function/', 'release/', 'archive/',
                     'Draft PR', 'Squash and merge', '--force-with-lease', 'git revert',
                     'git pull --ff-only origin develop',
                     'https://github.com/Lanpropro/DD_Monitor_Website', 'python tests/check_contributing.py',
                     'python tests/check_packages.py --host ../DD_Monitor_CE',
                     '源码清单必须与公开附件一致'):
            with self.subTest(text=text):
                self.assertIn(text, source)

    def test_issue_forms_and_automatic_labels(self):
        templates = {
            '1-bug.yml': ('labels: ["bug", "待确认"]', 'id: plugin_version',
                          'id: host_version', 'label: 复现情况', '稳定复现', '偶发', '尚不确定'),
            '2-feature.yml': ('labels: ["enhancement", "待确认"]',
                              'label: 使用场景与当前不便', 'label: 希望的功能或改进'),
            '3-question.yml': ('labels: ["question", "待确认"]', 'id: plugin_version',
                               'id: host_version', 'label: 想咨询的问题'),
        }
        directory = ROOT / '.github/ISSUE_TEMPLATE'
        plugin_names = [json.loads(path.read_text(encoding='utf-8'))['name']
                        for path in (ROOT / 'plugins').glob('*/plugin.json')]
        for filename, expected in templates.items():
            source = (directory / filename).read_text(encoding='utf-8')
            with self.subTest(template=filename):
                for text in expected:
                    self.assertIn(text, source)
                for plugin_name in plugin_names:
                    self.assertIn(f'- {plugin_name}', source)
                self.assertIn('name:', source)
                self.assertIn('description:', source)
        self.assertIn('blank_issues_enabled: true',
                      (directory / 'config.yml').read_text(encoding='utf-8'))

        workflow_path = ROOT / '.github/workflows/issue-labels.yml'
        workflow = workflow_path.read_text(encoding='utf-8')
        for text in ('types: [opened, edited]', 'issues: write', '待确认', '待复现',
                     '处理中', '待验收', '已完成', '暂缓', '复现：稳定', '复现：偶发',
                     '复现：不确定', "event['action'] == 'opened'", 'urllib.error.HTTPError'):
            with self.subTest(workflow=text):
                self.assertIn(text, workflow)
        script = textwrap.dedent(workflow.split('        run: |\n', 1)[1])
        compile(script, str(workflow_path), 'exec')
        tree = ast.parse(script)
        label_assignment = next(node for node in tree.body
                                if isinstance(node, ast.Assign)
                                and any(isinstance(target, ast.Name)
                                        and target.id == 'labels'
                                        for target in node.targets))
        self.assertEqual(ast.literal_eval(label_assignment.value), {
            '待确认': ('FEF2C0', '新反馈，尚待核实问题类型、范围或处理方向'),
            '待复现': ('D4C5F9', '已收到异常反馈，仍需复现或补充现场证据；不代表不存在问题'),
            '处理中': ('1D76DB', '正在分析或开发；不代表已经修复'),
            '待验收': ('FBCA04', '已有实现或修复，等待人工复测确认'),
            '已完成': ('0E8A16', '已确认修复或完成；是否已发布以版本说明为准'),
            '暂缓': ('D93F0B', '暂不推进，保留问题和已知证据；不等于已解决'),
            '复现：稳定': ('0E8A16', '报告者表示能够稳定复现；不代表维护者已复现或确认根因'),
            '复现：偶发': ('FBCA04', '报告者表示异常偶发，尚需结合现场记录判断'),
            '复现：不确定': ('C5DEF5', '报告者尚不确定复现规律，不表示问题不存在'),
        })

        guide = (ROOT / 'CONTRIBUTING.md').read_text(encoding='utf-8')
        self.assertIn('issues/new/choose', guide)
        self.assertIn('旧 Issue 未填写该字段时不会推断分类', guide)
        self.assertIn('同一问题通常保留一个当前状态', guide)

    def test_website_is_maintained_in_the_standalone_repository(self):
        self.assertFalse((ROOT / 'package.json').exists())
        self.assertFalse((ROOT / 'tests/website.test.mjs').exists())
        self.assertFalse((ROOT / 'docs/.vitepress/config.mjs').exists())
        self.assertIn('https://github.com/Lanpropro/DD_Monitor_Website',
                      (ROOT / 'WEBSITE.md').read_text(encoding='utf-8'))

    def test_readme_entry_and_local_links(self):
        readme = (ROOT / 'README.md').read_text(encoding='utf-8')
        self.assertIn('(CONTRIBUTING.md)', readme)
        self.assertRegex(
            readme,
            r'\[!\[[^\]]+\]\(https://contrib\.rocks/image\?repo=Lanpropro/DD_Monitor_Plugins\)\]'
            r'\(https://github\.com/Lanpropro/DD_Monitor_Plugins/graphs/contributors\)',
        )
        documents = ['README.md', 'CONTRIBUTING.md', 'docs/repository-layout.md',
                     'docs/releases/README.md', 'docs/archive/README.md',
                     'docs/development/domestic-modules.md',
                     'plugins/DDCut_Replay/README.md']
        documents += [str(path.relative_to(ROOT)) for path in (ROOT / 'docs/changes').glob('*.md')]
        for relative in documents:
            document = ROOT / relative
            source = document.read_text(encoding='utf-8')
            links = re.findall(r'\]\(([^)]+)\)', source)
            links += re.findall(r'href="([^"]+)"', source)
            links += re.findall(r'src="([^"]+)"', source)
            for link in links:
                if '://' not in link and not link.startswith('#'):
                    with self.subTest(document=relative, link=link):
                        self.assertTrue((document.parent / link.split('#', 1)[0]).is_file(), link)

    def test_readme_showcases_each_plugin_with_author_credit(self):
        readme = (ROOT / 'README.md').read_text(encoding='utf-8')
        rows = [line for line in readme.splitlines()
                if line.startswith('|') and re.search(r'\]\(plugins/[^/]+/README\.md\)', line)]
        platform_table = readme.split('## 直播平台', 1)[1].split('<details>', 1)[0]
        manifests = list((ROOT / 'plugins').glob('*/plugin.json'))
        self.assertEqual(len(rows), len(manifests))
        release_sources = json.loads((ROOT / 'docs/releases/sources.json').read_text(encoding='utf-8'))
        release_tags = {entry['tag'] for entry in release_sources['entries']
                        if entry['status'] != 'archived_verified'}
        prepared = {entry['tag']: entry['file'] for entry in release_sources['entries']
                    if entry['status'] == 'prepared'}
        bundled = {entry['tag']: entry['superseded_by_url'] for entry in release_sources['entries']
                   if 'superseded_by_url' in entry}
        platforms = {
            'domestic_live': {'huya', 'douyu', 'douyin'},
            'global_live': {'twitch', 'youtube'},
            'bili_live': {'bilibili'},
            'bili_watchlater': {'bilibili'},
        }
        for path in manifests:
            manifest = json.loads(path.read_text(encoding='utf-8'))
            plugin_id = manifest['id']
            with self.subTest(plugin=plugin_id):
                matches = [row for row in rows if f'](plugins/{path.parent.name}/README.md)' in row]
                self.assertEqual(len(matches), 1)
                row = matches[0]
                author = manifest.get('author', 'Lanpropro')
                self.assertIn(f'[@{author}](https://github.com/{author})', row)
                if plugin_id == 'bili_watchlater':
                    self.assertIn('[@Mrhaimian](https://github.com/Mrhaimian)', row)
                    self.assertIn('0.8 热修复 1', row)
                download = re.search(
                    r'\[(?:v([\d.]+)|([\d.]+) preview)\]'
                    r'\(https://github\.com/Lanpropro/DD_Monitor_Plugins/releases/tag/([^/)]+)\)', row)
                if download:
                    tag = download[3]
                    tag_prefix = f'{plugin_id.replace("_", "-")}-v'
                    if download[2]:
                        self.assertRegex(tag, rf'^{tag_prefix}{re.escape(download[2])}-pre\.\d+$')
                    else:
                        self.assertEqual(tag, tag_prefix + download[1])
                    self.assertIn(tag, release_tags)
                else:
                    candidate = f'{plugin_id.replace("_", "-")}-v{manifest["version"]}'
                    if '-preview.' in manifest['version'] and candidate not in prepared:
                        self.assertIn(candidate, release_tags)
                        self.assertIn(f"[v{manifest['version']}](https://github.com/Lanpropro/"
                                      f"DD_Monitor_Plugins/releases/tag/{candidate})", row)
                    elif candidate in bundled:
                        self.assertIn(f'[本体内置]({bundled[candidate]})', row)
                    else:
                        self.assertIn(candidate, prepared)
                        self.assertIn(f'(docs/releases/{prepared[candidate]})', row)
                icons = re.findall(r'<img src="docs/assets/platforms/([^"/]+)\.png"', row)
                self.assertEqual(set(icons), platforms.get(plugin_id, set()))
                if 'icon' in manifest:
                    self.assertIn(f'<img src="plugins/{plugin_id}/{manifest["icon"]}"', row)
                if row in platform_table:
                    self.assertRegex(row.split(' | ')[1], r'^(公开)?直播播放、(?:画质选择|固定 720p|自动画质)(?:、|$)')

    def test_release_notes_are_indexed_in_one_directory(self):
        self.assertFalse(list(ROOT.glob('RELEASE-*.md')))
        directory = ROOT / 'docs/releases'
        index = (directory / 'README.md').read_text(encoding='utf-8')
        notes = list(directory.glob('RELEASE-*.md'))
        self.assertTrue(notes)
        for note in notes:
            with self.subTest(note=note.name):
                self.assertIn(f']({note.name})', index)

    def test_legacy_platform_bundles_mark_support_status_and_keep_downloads(self):
        directory = ROOT / 'docs/releases'
        entries = json.loads((directory / 'sources.json').read_text(encoding='utf-8'))['entries']
        index = (directory / 'README.md').read_text(encoding='utf-8')
        status = '旧版兼容 · 已停止维护'
        for tag, replacements in (
                ('domestic-live-v2.0', ('huya', 'douyu', 'douyin')),
                ('global-live-v1.2', ('twitch', 'youtube', 'chzzk'))):
            with self.subTest(tag=tag):
                entry = next(item for item in entries if item['tag'] == tag)
                self.assertEqual(entry['status'], 'online')
                self.assertIn(status, entry['release_name'])
                row, = [line for line in index.splitlines() if f'/releases/tag/{tag})' in line]
                self.assertIn(status, row)
                notes = (directory / entry['file']).read_text(encoding='utf-8')
                self.assertIn(status, notes)
                for platform in replacements:
                    self.assertIn(f'/releases/tag/{platform}-live-v', notes)

    def test_watchlater_151_notes_cover_links_history_and_guest_startup(self):
        directory = ROOT / 'docs/releases'
        entries = json.loads((directory / 'sources.json').read_text(encoding='utf-8'))['entries']
        entry = next(item for item in entries if item['tag'] == 'bili-watchlater-v1.5.1')
        notes = (directory / entry['file']).read_text(encoding='utf-8')
        for expected in ('bili_watchlater-1.5.1.zip', 'Ctrl+V', '本机播放列表', '不会自动加入',
                         'DASH', '切换账号', '0.8 热修复 1', '/commit/' + entry['base_commit']):
            self.assertIn(expected, notes)

    def test_watchlater_154_notes_cover_audio_recovery_and_pause_overlay(self):
        directory = ROOT / 'docs/releases'
        entries = json.loads((directory / 'sources.json').read_text(encoding='utf-8'))['entries']
        entry = next(item for item in entries if item['tag'] == 'bili-watchlater-v1.5.4')
        notes = (directory / entry['file']).read_text(encoding='utf-8')
        for expected in ('bili_watchlater-1.5.4.zip', '再次断音', '备用线路', '暂停图标',
                         '0.8 热修复 1', '/commit/' + entry['base_commit']):
            self.assertIn(expected, notes)

    def test_watchlater_153_notes_cover_loading_and_removal(self):
        directory = ROOT / 'docs/releases'
        entries = json.loads((directory / 'sources.json').read_text(encoding='utf-8'))['entries']
        entry = next(item for item in entries if item['tag'] == 'bili-watchlater-v1.5.3')
        notes = (directory / entry['file']).read_text(encoding='utf-8')
        for expected in ('bili_watchlater-1.5.3.zip', '同步扫光', '浏览位置', '从播放列表移除',
                         '从稍后再看删除', '撤回', '0.8 热修复 1', '/commit/' + entry['base_commit']):
            self.assertIn(expected, notes)

    def test_watchlater_152_notes_cover_track_recovery(self):
        directory = ROOT / 'docs/releases'
        entries = json.loads((directory / 'sources.json').read_text(encoding='utf-8'))['entries']
        entry = next(item for item in entries if item['tag'] == 'bili-watchlater-v1.5.2')
        notes = (directory / entry['file']).read_text(encoding='utf-8')
        for expected in ('bili_watchlater-1.5.2.zip', '备用线路', '音轨', '播放进度', '普通直播',
                         'DASH', '0.8 热修复 1', '/commit/' + entry['base_commit']):
            self.assertIn(expected, notes)

    def test_watchlater_15_notes_cover_quality_drag_and_failover(self):
        directory = ROOT / 'docs/releases'
        entries = json.loads((directory / 'sources.json').read_text(encoding='utf-8'))['entries']
        entry = next(item for item in entries if item['tag'] == 'bili-watchlater-v1.5')
        notes = (directory / entry['file']).read_text(encoding='utf-8')
        for expected in ('bili_watchlater-1.5.zip', '默认播放画质', '完整标题', '解除关联',
                         '备用线路', '重新取流一次', '0.8 热修复 1', '/commit/' + entry['base_commit']):
            self.assertIn(expected, notes)

    def test_watchlater_14_notes_cover_progress_privacy_and_compatibility(self):
        directory = ROOT / 'docs/releases'
        entries = json.loads((directory / 'sources.json').read_text(encoding='utf-8'))['entries']
        entry = next(item for item in entries if item['tag'] == 'bili-watchlater-v1.4')
        notes = (directory / entry['file']).read_text(encoding='utf-8')
        for expected in ('bili_watchlater-1.4.zip', '选集', '默认向 B 站同步观看进度',
                         '关闭「同步观看进度到 B 站」', '本机断点', '单排底栏',
                         '0.8 热修复 1', '/commit/' + entry['base_commit']):
            self.assertIn(expected, notes)

    def test_watchlater_131_notes_cover_playback_and_upgrade(self):
        directory = ROOT / 'docs/releases'
        entries = json.loads((directory / 'sources.json').read_text(encoding='utf-8'))['entries']
        entry = next(item for item in entries if item['tag'] == 'bili-watchlater-v1.3.1')
        notes = (directory / entry['file']).read_text(encoding='utf-8')
        for expected in ('bili_watchlater-1.3.1.zip', '自动追帧', '空格键', '0.8 热修复 1',
                         '/commit/' + entry['base_commit']):
            self.assertIn(expected, notes)

    def test_watchlater_13_notes_link_the_released_source(self):
        directory = ROOT / 'docs/releases'
        entries = json.loads((directory / 'sources.json').read_text(encoding='utf-8'))['entries']
        entry = next(item for item in entries if item['tag'] == 'bili-watchlater-v1.3')
        notes = (directory / entry['file']).read_text(encoding='utf-8')
        self.assertIn(f'https://github.com/Lanpropro/DD_Monitor_Plugins/commit/{entry["source_commit"]}', notes)
        self.assertIn('0.8 热修复 1', notes)

    def test_douyin_11_notes_link_the_released_source_and_explain_compatibility(self):
        directory = ROOT / 'docs/releases'
        entries = json.loads((directory / 'sources.json').read_text(encoding='utf-8'))['entries']
        entry = next(item for item in entries if item['tag'] == 'douyin-live-v1.1')
        notes = (directory / entry['file']).read_text(encoding='utf-8')
        self.assertIn(f'https://github.com/Lanpropro/DD_Monitor_Plugins/commit/{entry["source_commit"]}', notes)
        self.assertIn(entry['assets'][0]['name'], notes)
        self.assertIn('等待开播确认房间', notes)
        self.assertIn('1.1.2', notes)

    def test_release_archive_sources_match_saved_bodies(self):
        directory = ROOT / 'docs/releases'
        sources = json.loads((directory / 'sources.json').read_text(encoding='utf-8'))
        entries = sources['entries']
        index = (directory / 'README.md').read_text(encoding='utf-8')
        online = index.split('## 当前在线发布说明', 1)[1].split('## ', 1)[0]
        self.assertEqual(len({entry['tag'] for entry in entries}), len(entries))
        self.assertEqual({entry['file'] for entry in entries},
                         {path.name for path in directory.glob('RELEASE-*.md')})
        for entry in entries:
            with self.subTest(tag=entry['tag']):
                data = (directory / entry['file']).read_bytes().replace(b'\r\n', b'\n')
                self.assertEqual(hashlib.sha256(data).hexdigest(), entry['sha256'])
                if entry['status'] in ('online', 'archived_verified'):
                    self.assertTrue(entry['last_edit_verified'])
                    self.assertEqual(entry['source_kind'], 'github_release')
                    self.assertIn('release_updated_at', entry)
                    if entry['status'] == 'online' and 'prerelease' in entry:
                        self.assertEqual(entry['file'] in online, not entry['prerelease'])
                    if entry['status'] == 'archived_verified':
                        self.assertRegex(entry['source_commit'], r'^[0-9a-f]{40}$')
                        if 'superseded_by_url' in entry:
                            self.assertRegex(entry['superseded_by_url'],
                                             r'^https://github\.com/Lanpropro/DD_Monitor_CE/releases/tag/v[0-9.]+$')
                        else:
                            self.assertIn(entry['superseded_by'], {item['tag'] for item in entries})
                        self.assertTrue(entry['plugin_author'])
                        self.assertTrue(entry['release_author'])
                        self.assertIn('archived_at', entry)
                        self.assertIn('/tree/' + entry['tag'], index)
                        self.assertNotIn(entry['file'], online)
                        self.assertTrue(entry['assets'])
                        for asset in entry['assets']:
                            self.assertGreater(asset['size'], 0)
                            self.assertRegex(asset['sha256'], r'^[0-9a-f]{64}$')
                            self.assertIn('/releases/download/' + entry['tag'] + '/', asset['url'])
                elif entry['status'] == 'prepared':
                    self.assertFalse(entry['last_edit_verified'])
                    self.assertEqual(entry['source_kind'], 'repository_candidate')
                    self.assertRegex(entry['base_commit'], r'^[0-9a-f]{40}$')
                    self.assertNotIn('release_id', entry)
                    self.assertIn(f']({entry["file"]})', (directory / 'README.md').read_text(encoding='utf-8'))
                else:
                    self.assertFalse(entry['last_edit_verified'])
                    self.assertIn(entry['source_kind'], ('release_backup', 'repository_history'))
                    if entry['source_kind'] == 'repository_history':
                        self.assertRegex(entry['source_commit'], r'^[0-9a-f]{40}$')

    def test_each_plugin_has_an_incremental_change_log(self):
        directory = ROOT / 'docs/changes'
        index = (directory / 'README.md').read_text(encoding='utf-8')
        for manifest in (ROOT / 'plugins').glob('*/plugin.json'):
            plugin_id = manifest.parent.name.lower()
            with self.subTest(plugin=plugin_id):
                note = directory / f'{plugin_id}.md'
                source = note.read_text(encoding='utf-8')
                self.assertIn(f']({note.name})', index)
                self.assertIn(f'`{plugin_id}`', source)
                self.assertIn('## 待发布', source)
                if '尚无公开发布' in source:
                    self.assertIn(f'](../releases/RELEASE-{plugin_id.replace("_", "-")}-v', source)
                else:
                    self.assertRegex(source, r'https://github\.com/Lanpropro/DD_Monitor_Plugins/(?:releases/tag|tree)/')
                if plugin_id == 'bili_watchlater':
                    self.assertIn('## 已发布 v1.0', source)
                    self.assertIn('## 已发布 v1.1', source)
                    self.assertIn('/tree/bili-watchlater-v1.1', source)
                    self.assertIn('## 已发布 v1.2', source)
                    self.assertIn('/tree/bili-watchlater-v1.2', source)
                    self.assertNotIn('/releases/download/bili-watchlater-v1.2/', source)
                    self.assertIn('## 已发布 v1.3', source)
                    self.assertIn('/tree/bili-watchlater-v1.3)', source)
                    self.assertNotIn('/releases/download/bili-watchlater-v1.3/', source)
                    self.assertIn('## 已发布 v1.3.1', source)
                    self.assertIn('/tree/bili-watchlater-v1.3.1)', source)
                    self.assertNotIn('/releases/download/bili-watchlater-v1.3.1/', source)
                    self.assertIn('## 已发布 v1.4', source)
                    self.assertIn('/tree/bili-watchlater-v1.4)', source)
                    self.assertNotIn('/releases/download/bili-watchlater-v1.4/', source)
                    self.assertIn('## 已发布 v1.5', source)
                    self.assertIn('/tree/bili-watchlater-v1.5)', source)
                    self.assertNotIn('/releases/download/bili-watchlater-v1.5/', source)
                    self.assertIn('## 已发布 v1.5.1', source)
                    self.assertIn('/tree/bili-watchlater-v1.5.1)', source)
                    self.assertNotIn('/releases/download/bili-watchlater-v1.5.1/', source)
                    self.assertIn('## 已发布 v1.5.2', source)
                    self.assertIn('/tree/bili-watchlater-v1.5.2)', source)
                    self.assertNotIn('/releases/download/bili-watchlater-v1.5.2/', source)
                    self.assertIn('## 已发布 v1.5.3', source)
                    self.assertIn('/tree/bili-watchlater-v1.5.3)', source)
                    self.assertNotIn('/releases/download/bili-watchlater-v1.5.3/', source)
                    self.assertIn('## 已发布 v1.5.4', source)
                    self.assertIn('/releases/tag/bili-watchlater-v1.5.4)', source)
                    self.assertIn('验收通过', source)
                    self.assertIn('/tree/bili-watchlater-v1.0', source)
        self.assertIn('(docs/changes/README.md)', (ROOT / 'README.md').read_text(encoding='utf-8'))
        self.assertIn('(docs/changes/README.md)', (ROOT / 'CONTRIBUTING.md').read_text(encoding='utf-8'))

    def test_completed_plan_is_archived(self):
        relative = 'plans/2026-10-23-bili-live-experience.md'
        self.assertFalse((ROOT / 'docs/superpowers' / relative).exists())
        self.assertTrue((ROOT / 'docs/archive' / relative).is_file())

    def test_documentation_center_matches_manifests_and_local_links(self):
        current = (ROOT / 'docs/changes/match_sync.md').read_text(encoding='utf-8')
        self.assertIn('pull/65) 已按维护者要求关闭，未合并', current)
        self.assertIn('实现分支保留', current)
        self.assertNotIn('仍在未合并的 Draft PR 中', current)
        history = (ROOT / 'docs/archive/match-sync-development-through-20261116.md').read_text(encoding='utf-8')
        self.assertIn('状态补记', history)
        self.assertIn('Draft PR65', history)
        center = (ROOT / 'docs/README.md').read_text(encoding='utf-8')
        self.assertIn('(docs/README.md)', (ROOT / 'README.md').read_text(encoding='utf-8'))
        self.assertIn('(docs/README.md)', (ROOT / 'CONTRIBUTING.md').read_text(encoding='utf-8'))
        for manifest in (ROOT / 'plugins').glob('*/plugin.json'):
            version = json.loads(manifest.read_text(encoding='utf-8'))['version']
            self.assertRegex(
                center,
                rf'\|[^\n]*\| {re.escape(version)} \| \[README\]\(\.\./plugins/{manifest.parent.name}/README\.md\) \|',
            )

        documents = [
            ROOT / 'docs/README.md', ROOT / 'docs/development/README.md',
            ROOT / 'docs/standards/documentation.md', ROOT / 'docs/archive/README.md',
            ROOT / 'docs/changes/domestic_live.md', ROOT / 'docs/changes/match_sync.md',
            ROOT / 'plugins/bili_live/README.md', ROOT / 'plugins/domestic_live/README.md',
            ROOT / 'plugins/match_sync/README.md',
            ROOT / 'plugins/chzzk_live/README.md', ROOT / 'plugins/chzzk_live/ACCEPTANCE.md',
        ]
        for document in documents:
            for target in re.findall(r'\]\(([^)]+)\)', document.read_text(encoding='utf-8')):
                if '://' in target or target.startswith(('#', 'mailto:')):
                    continue
                destination = document.parent / target.split('#', 1)[0]
                with self.subTest(document=document, target=target):
                    self.assertTrue(destination.exists())

    def test_development_guide_preserves_candidate_build_and_verified_draft_release(self):
        guide = (ROOT / 'docs/development/README.md').read_text(encoding='utf-8')
        for entry in ('python tools/build_plugins.py', 'python tests/check_packages.py',
                      'tools/verify_plugin_release.py', '--build', '草稿 Release',
                      '../../CONTRIBUTING.md#新版本发布门槛', '../../.github/workflows/publish-plugin.yml'):
            with self.subTest(entry=entry):
                self.assertIn(entry, guide)
        workflow = (ROOT / '.github/workflows/publish-plugin.yml').read_text(encoding='utf-8')
        self.assertIn('tools/verify_plugin_release.py', workflow)
        self.assertLess(workflow.index('tools/verify_plugin_release.py'), workflow.index('--draft=false'))

    def test_publication_workflow_reports_required_closeout(self):
        workflow = (ROOT / '.github/workflows/publish-plugin.yml').read_text(encoding='utf-8')
        publish, closeout = workflow.split('      - name: Report required release closeout\n', 1)
        self.assertIn('--draft=false', publish)
        self.assertIn('GITHUB_STEP_SUMMARY', closeout)
        self.assertIn('CONTRIBUTING.md#发布收尾', closeout)
        guide = (ROOT / 'CONTRIBUTING.md').read_text(encoding='utf-8')
        steps = guide.split('### 发布收尾\n', 1)[1].split('此门槛适用于后续新发布。', 1)[0]
        for required in ('官网', '插件商店', 'results/plugins/', 'SHA-256', '全部上传附件', '保留 Git 标签'):
            self.assertIn(required, steps)
        self.assertLess(steps.index('归档被替代的旧版'), steps.index('删除旧 Release 并核验'))

    def test_global_readme_names_current_host_playback_and_test_root(self):
        guide = (ROOT / 'plugins/global_live/README.md').read_text(encoding='utf-8')
        self.assertIn('libmpv', guide)
        self.assertNotIn('VLC', guide)
        self.assertIn('本体源码根目录', guide)
        self.assertIn('(../../docs/assets/platforms/README.md)', guide)
        self.assertTrue((ROOT / 'docs/assets/platforms/README.md').is_file())

    def test_integrated_pending_changes_keep_acceptance_and_release_separate(self):
        for plugin_id, commit in (('bili_live', 'ddd502a'), ('domestic_live', '7c1e8bf')):
            current = (ROOT / 'docs/changes' / (plugin_id + '.md')).read_text(encoding='utf-8')
            pending = current.split('## 待发布', 1)[1].split('## 已发布', 1)[0]
            with self.subTest(plugin=plugin_id):
                self.assertIn(commit, pending)
                self.assertIn('源码已合入 `develop`', pending)
                self.assertNotIn('尚未合入 develop', pending)
                self.assertIn('待人工验收', pending)
                self.assertIn('尚未公开发布', pending)

    def test_public_release_sources_have_matching_local_notes(self):
        directory = ROOT / 'docs/releases'
        index = (directory / 'README.md').read_text(encoding='utf-8')
        tags = re.findall(
            r'https://github\.com/Lanpropro/DD_Monitor_Plugins/releases/tag/([^\s)]+)',
            index)
        self.assertTrue(tags)
        self.assertEqual(len(tags), len(set(tags)))
        for tag in tags:
            with self.subTest(tag=tag):
                note = directory / f'RELEASE-{tag}.md'
                self.assertIn(f']({note.name})', index)
                heading = note.read_text(encoding='utf-8').splitlines()[0]
                self.assertTrue(heading.startswith('# '))
                version = tag.rsplit('-v', 1)[1]
                if '-pre.' in version:
                    self.assertTrue(heading.endswith(' ' + version.split('-pre.', 1)[0] + ' preview'))
                else:
                    self.assertTrue(heading.endswith(' v' + version))


if __name__ == '__main__':
    unittest.main()
