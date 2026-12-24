# 轻工具箱 IndexNow

生产分支为 `main`，自定义域名为 `tools.cqzzz.top`。沿用 Cloudflare Pages 和 GitHub Actions，脚本只用 Python 标准库和 Git。首次启用时单独部署这个补丁，工作流会把当时的规范页面记为基线，提交数为零。同一次部署夹带的页面改动也会进入初始基线。

## 部署与提交

1. Astro 构建后沿用 `npm run qa:seo` 校验站点路由、canonical、noindex、重定向和 Sitemap。在 `dist/sitemap-index.xml` 引用的子地图中读取规范 URL，按页面 HTML 字节生成摘要。ISS 工具额外计入 TLE 的两行轨道参数，忽略单独变化的抓取时间。被索引的页面 HTML 中资源引用发生变化也算修改；未体现在 HTML 或上述两行中的外部资源变化不单独触发通知。
2. 部署包含根目录密钥文件和 `/indexnow-manifest.json`。清单仅含公开规范 URL 与摘要。Wrangler 成功后，独立的 `indexnow` 作业从生产域名取回这两份文件，检查清单与本次构建逐字节匹配、密钥正文正确。生产域名尚未切换时会短暂重试。生产校验失败会结束通知作业，可在 Actions 看错误信息。
3. 比较清单和 `indexnow-state` 分支记录的快照。新增、修改和从可索引集合移除的 URL 一起提交；改名产生旧、新两个 URL。移除项使用原 URL。文件缺失、Sitemap 损坏或现存状态文件异常会中止。没有变化时不调用提交接口。
4. 使用单一公共入口 `https://api.indexnow.org/indexnow`，每批最多 1,000 条。每一批收到 HTTP 200 或 202，便把结果与该批快照更新一起提交到状态分支。200 表示已收到，202 表示已收到且密钥待验证。两者均不证明抓取或收录。收录与展示仍以 Bing Webmaster Tools 等数据为准。
5. 同一分支的部署及通知串行执行。状态不依赖 runner 缓存或有期限的 artifact。后续部署与上一次已确认的状态比较，中间失败的多次变化会合并成最新状态。

## 记录和恢复

- Actions 的 `indexnow` 作业摘要给出建档、零变化、批次状态和错误。`indexnow-state:submissions.jsonl` 按批保留 UTC 时间、部署 SHA、运行 ID、尝试序号、变更种类、URL 和结果；HTTP 错误附状态码。零变化运行只写摘要。`state.json` 保存基线及后续已接收的摘要。
- 只有通知作业使用内置 `GITHUB_TOKEN` 的 `contents: write`。首次运行会自动建立只含账本的孤立分支 `indexnow-state`，需要仓库规则允许 Actions 创建和更新它。部署仍只需原有权限与 Cloudflare 凭据。保留这个分支；删除后下一次运行会重新建基线。它不匹配现有部署工作流的 push 分支过滤条件。
- 400/422 查看提交的 URL 和站点配置，403 检查根目录验证文件。429 或 5xx、超时都保留未确认差异，通知作业报错。有效的 Retry-After 会写入状态，在其到期前跳过 POST；没有该头时等下次运行。修正问题后可仅重跑失败的通知作业，或等下一次生产部署。已经发布的站点继续服务。
- 若服务端已收到请求，但连接中断或写回 Git 账本失败，下一次可能重发该批。日志中的超时只能说明本地未获得确认。检查 Actions 的失败原因和状态分支写入权限即可。重复运行同一份已确认内容不会再次 POST。
- 若恢复前版本又有变化，以最新生产清单为准。旧运行重试时，若线上清单已不同，会停止。需要修复状态分支时请从其 Git 历史恢复最后可靠的账本。

## 本地验证

在仓库根目录运行离线回归测试：

```bash
python3 -B -m unittest discover -s scripts/seo/indexnow -p 'test_*.py' -v
```

用实际 Astro 产物验证清单生成：

```bash
npm ci
npm run build
npm run qa:seo
python3 -B scripts/seo/indexnow/manifest.py dist
```

这组命令只构建和校验，不会提交 URL。查看分支与日志可在 GitHub 网页直接选择 `indexnow-state`。

协议文档见 [IndexNow 官方说明](https://www.indexnow.org/documentation)。
