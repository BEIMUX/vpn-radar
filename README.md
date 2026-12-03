# VPN Radar · GitHub 公开订阅工作台

在固定网页查看候选，按需运行 GitHub Actions 搜索和核对公开订阅文件。每轮最多 8 条；不足时按实际数量显示。默认维护窗口 7 天，单次检查。

**网页：<https://beimux.github.io/vpn-radar/>**

**运行新任务：<https://github.com/BEIMUX/vpn-radar/actions/workflows/check.yml>**

## 手机使用

1. 用 Safari 打开工作台，可添加到主屏幕。查看结果和复制链接无需登录。
2. 点击“运行新一轮”，在 GitHub 登录拥有仓库写权限的账号，点击 **Run workflow**，再确认运行。
3. 任务完成后回到工作台，点击“刷新结果”。页面处于前台时也会每 30 秒检查新报告。
4. 结果可逐条复制或一次复制全部。详情默认折叠；浏览器拒绝剪贴板写入时会出现长按全选复制框。

首次部署需由仓库所有者在 Settings → Pages 中将 Source 选为 GitHub Actions。若网页发布失败而筛选已完成，可运行“发布已有结果”工作流，只发布现有报告，不重新筛选。

任务会排队，需要等 GitHub 分配运行器。网页会展示最近已发布的报告，不能把旧报告当作新一轮正在运行的结果。运行日志和取消操作在 GitHub 任务页。

## 检查范围

- 搜索 GitHub 的英文、中文、俄文、波斯文和西语公开项目，以及 GitLab 的公开项目；按发布者交错选取原生订阅文件及 README 标出的公开订阅地址。
- 通过 HTTP(S) 下载公开文件，限制单次大小，解析受支持的 URI / Base64 和 YAML；只有原生 URI / Base64 进入最多 8 条的返回清单。
- 根据 GitHub/GitLab 对应文件、对应分支的最近提交时间检查维护日期，不能用仓库整体活跃代替。其他来源的 Last-Modified 明确标为发布者声明。过期、日期不明和接口限流不算通过。
- 排除交接摘要中已知来源，以及本 GitHub 版本已展示的地址、仓库和高度重合内容。三个指定保留源的准确链接仍待补充。
- **原云端和本地私人历史未迁移，因此完整历史去重仍有缺口。** 本项目的结果与历史报告是公开的。这里只发布公开来源的元数据，不发布节点配置、密码或 GitHub 凭证。
- 当前没有节点连接、代理监听、下载测速或客户端导入测试。**文件可读、近期更新，不等于节点在线、高速或稳定。** Shadowrocket 和 v2rayN 的实际导入均未验证。

## 设置

手动运行时可设置维护天数、候选检查上限和是否二次核对。默认 7 天、检查最多 24 个候选、二次核对关闭；单次检查返回到 8 条后会停止读取新候选。

`config.json` 可补充 `public_sources` 和三个保留来源的准确地址。这里的文件和运行结果均公开，**只填写可以公开分享的订阅地址**，不要填私人订阅或账号密钥。不要把旧部署的 `data/`、认证文件、代理配置或浏览器数据上传。

`site/data/latest.json` 是最近结果，`history.json` 保留最近 20 份报告；`seen.json` 保存本站已展示来源的地址/仓库摘要和最近最多 100,000 个节点配置摘要，帮助后续去重。摘要不能代替完整旧历史。

## 费用与部署

采用公开仓库、GitHub Pages 和标准 `ubuntu-24.04` 运行器，不使用付费大运行器或其他付费服务。工作流在私有仓库中不会执行；没有定时保活或常驻后台。GitHub 的服务限制、额度和可访问性仍适用。

只将 `site/` 发布到 Pages。后台程序是一次性文件核对任务，结束后退出；不运行 HTTP 或代理服务器。官方 Actions 固定到提交 SHA。

## 本地开发

需要 Python 3.10+ 和 PyYAML；运行 `python -m pip install -r requirements.txt` 后，可执行：

```sh
python -m unittest discover -s tests -v
python batch.py --repository BEIMUX/vpn-radar
```

这会生成本地报告，不会自行推送到 GitHub。网页测试另需本机安装的 Playwright 和 Chromium，使用 `node tests/test_site.cjs`。
