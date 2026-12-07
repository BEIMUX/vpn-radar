# vpn-radar 密码工作台 · 从零接手部署说明（Cloudflare）

> 目标：**谁拿到 GitHub 仓库，都能直接接手**，不用再找原来建站的那个账号。
> 旧的托管是 ChatGPT Sites，项目绑在原账号上，数据库和密钥都在它那边，
> 仓库里既没有部署配置，工作流里还写死了旧地址。这份说明 + `wrangler.toml`
> 就是脱离绑定的改造：代码、配置、数据、部署步骤全在 GitHub 里。

密码版本身是标准 Cloudflare Worker + D1 数据库（`worker/gateway.mjs`，
只依赖 `env.DB`、`env.VAULT_KEY`、`env.SETUP_HASH`），订阅文件本身在
GitHub Pages（`beimux.github.io/vpn-radar/sub.txt`），**换工作台托管不会
影响订阅本身**，GitHub Actions 每天照常更新。

## 前置准备

- 一个 Cloudflare 账号（免费套餐即可起步）
- Node.js 18+（本机只要能跑 `node build.mjs` 就行）
- Wrangler：不用全局装，`npx wrangler` 现用现下即可
- 克隆好的仓库：`git clone https://github.com/BEIMUX/vpn-radar.git`

## 接手五步

### 第 1 步：建 D1 数据库

```bash
npx wrangler d1 create vpn-radar
```

把命令返回的 `database_id` 填进 `password-console/wrangler.toml`，
替换 `REPLACE_WITH_YOUR_D1_DATABASE_ID`。然后建表（只有一张
`radar_state(key, value)` 表，见 `password-console/drizzle/0000_radar.sql`）：

```bash
cd password-console
npx wrangler d1 migrations apply vpn-radar --remote
```

### 第 2 步：生成两个密钥，设为 secrets（只做一次）

**不要把真实值写进仓库、不要发在聊天里。** 两个密钥都只存在 Cloudflare 那边。

```bash
# ① VAULT_KEY：32 字节随机串，会话签名的密钥。换了它，旧的登录会话全部失效，
#    要重新登录；但访问密码本身存在 D1 里，不受影响。
node -e "console.log(require('node:crypto').randomBytes(32).toString('base64url'))"
npx wrangler secret put VAULT_KEY   # 粘贴上面生成的串

# ② 先选一个只用一次的 setup key（随机串，自己记好，初始化完就没用了）：
node -e "console.log(require('node:crypto').randomBytes(24).toString('base64url'))"
# ③ 用它算 SETUP_HASH（setup key 的 SHA-256，base64url）：
node -e "const c=require('node:crypto');console.log(c.createHash('sha256').update(process.argv[1]).digest('base64url'))" "<上面那串 setup key>"
npx wrangler secret put SETUP_HASH  # 粘贴算出来的哈希值
```

### 第 3 步：打包并部署

```bash
cd password-console
node build.mjs          # 生成 dist/server/index.js（内含第三版工作台界面）
npx wrangler deploy     # 部署前也会自动跑 node build.mjs
```

成功后会得到一个地址，例如 `https://vpn-radar-password-console.<子域名>.workers.dev`。
也可以在 Cloudflare 里绑自己的域名，地址就随域名走。

### 第 4 步：首次初始化，设两个密码

打开这个链接（把 `<SETUP_KEY>` 换成第 2 步那串只用一次的 setup key，
**不要把带 key 的链接发给别人**）：

```
https://<新地址>/setup#<SETUP_KEY>
```

设两个密码，各至少 8 位、互不相同：

- **访问密码**：以后进工作台用的；
- **管理密码**：改设置、提交新一轮核对用的，会话只有 15 分钟。

初始化时工作台会自动从 GitHub main 拉 `config.json` 做初始配置。
设好密码后，`setup key` 就失效了，不用再管它。

### 第 5 步：把新地址告诉 GitHub Actions（唯一要改的地址）

工作流 `.github/workflows/check.yml` 不再写死旧地址，它按这个顺序读：

```
仓库 Variables 的 RADAR_CONTROL_URL
  → 同名 Secrets 的 RADAR_CONTROL_URL
  → 占位地址 https://REPLACE-ME.example（没配就是它）
```

在 GitHub 仓库 **Settings → Secrets and variables → Actions → Variables**
里新建一个 Variable：

- 名字：`RADAR_CONTROL_URL`
- 值：新地址，例如 `https://vpn-radar-password-console.<子域名>.workers.dev`
  （**不要带末尾斜杠**）

配好后，GitHub Actions 的 OIDC 签名 audience 会自动跟着新地址走
（`control_client.py` 拿新地址当 audience 去换 token，工作台拿
`u.origin` 去验签），不用再改别的代码。

> ⚠️ 注意顺序：**PR 合并后、配好新地址之前**，定时任务会在
> “读取密码工作台设置”这一步失败——因为占位地址连不上。
> 所以部署当天就把这个变量配好，循环就恢复了。

### 第 6 步：恢复设置和自添来源（全新初始化时才需要）

初始化用的 `config.json` 兜底是刷新每 6 小时、上限 1000 节点；
而线上原来跑的是**每 2 小时**。进工作台 → 用管理密码解锁 →
设置里把**刷新间隔改成 2 小时**，节点上限保持 1000，维护天数保持 7 天。

8 条自动来源不用加，工作流会自动发现和维护。4 条自添来源按下表
在“我的来源”里逐条添加（2026-12-07 16:41 那轮核实，槽位 9–12）：

| 槽位 | 名字 | 订阅地址 |
| --- | --- | --- |
| 9 | 1（Ruk1ng001/freeSub） | `https://raw.githubusercontent.com/Ruk1ng001/freeSub/main/v2ray` |
| 10 | 2cnd（LeilaoMi） | `https://cdn.jsdelivr.net/gh/LeilaoMi/AutoMergePublicNodes-Optimized@main/output/verified.txt` |
| 11 | 3（free-nodes/v2rayfree） | `https://raw.githubusercontent.com/free-nodes/v2rayfree/main/sub` |
| 12 | 6（zhuhaiuk/free-nodes） | `https://raw.githubusercontent.com/zhuhaiuk/free-nodes/main/nodes.txt` |

### 第 7 步：验证

- 登录后顶部状态卡应显示最新的 GitHub 更新时间，对照
  `https://beimux.github.io/vpn-radar/data/subscription.json`
  里的 `last_successful_update` 和 `node_count`；
- 点一点固定导航、折叠分区、搜索筛选，确认是第三版界面；
- 等下一轮定时任务跑完，确认 GitHub Actions 不再报错。

## D1 备份与恢复

```bash
# 导出整个 D1（SQL 文件，含 settings、run_status 等全部内容）
npx wrangler d1 export vpn-radar --remote --output=radar-backup.sql

# 导入到一个新 D1（先建库、改 wrangler.toml 里的 database_id、建表，再导入）
npx wrangler d1 execute vpn-radar --remote --file=radar-backup.sql
```

注意两点：

- 直接把旧库 `settings` 那一行搬到新库，**密码不用改**（密码哈希和盐
  一起存在 D1 里）；但 `VAULT_KEY` 是新生成的，旧的登录会话会失效，
  重新登录一次就行。
- **旧 ChatGPT Sites 那个 D1 导不出来**：没有原 ChatGPT 账号，就没有
  办法导出它里面的数据。这正是这次改造的原因——以后定期用上面的
  命令把 D1 备份成 SQL 文件，存在自己手里，再换人接手就不用重建了。
  这次只能按第 6 步全新初始化、重设密码、按公开数据重建 4 条来源。

## 还有什么绑在别处

- `password-console/.openai/hosting.json` 是 Sites 时代的遗留文件，
  只作记录；`build.mjs` 现在没有它也能打包，Cloudflare 部署会忽略它。
- 订阅本身在 GitHub Pages，与工作台托管无关；旧版入口
  `ui/console.html` + `site/` 只是备用，不走密码版这条线。
- 安全逻辑没动：PBKDF2 密码哈希、HttpOnly + Secure + SameSite=Strict
  的 Cookie、管理会话 15 分钟、GitHub OIDC 签名校验、D1 全部原样。

## 接手清单（给下一个人的一句话版）

1. 建 Cloudflare 账号 + D1，填 `database_id`，跑迁移；
2. 生成 `VAULT_KEY`、`SETUP_HASH` 设为 secrets；
3. `node build.mjs && npx wrangler deploy`；
4. 打开 `/setup#<SETUP_KEY>` 设两个密码；
5. GitHub Variables 里配 `RADAR_CONTROL_URL`；
6. 管理里把刷新改成 2 小时，按上表加回 4 条自添来源；
7. 登录验证状态卡、导航、折叠，定期备份 D1。
