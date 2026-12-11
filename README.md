# 四级单词 · 每日复习邮件

> 按艾宾浩斯遗忘曲线，每天早上把「今天该复习的词」发到你邮箱；复习完**回一封邮件**就算打卡，
> 拍一张书页照片就能录新词。纯 Python 标准库，零第三方依赖，词库和进度全留在自己机器上。

- **先密后疏**：新词 1 → 2 → 4 → 7 → 15 → 30 → 60 天复习，忘了就回退两档、明天重来
- **主动回忆**：邮件里先只给英文（① 主动回忆），答案和记忆法在后面（② 对答案）—— 提取练习比反复朗读有效
- **手机闭环**：回邮件写回执、发「新词：」邮件、发单词表照片，全程不用打开电脑上的程序
- **回执只回编号**：`忘了 3 12 27` —— 手机上打字最少的方式，5 个字符就能打卡
- **主题行就是仪表盘**：`[四级 82/1800 打卡12天 今天27词] 12月11日 还剩182天`，不点开就知道进度
- **累了会自动减量**：连续 3 天没回执，今天的量自动砍半 —— 不堆任务，先帮你找回节奏
- **可选 AI**：一个 API Key 就自动补音标 / 释义 / 例句 / 词根记忆法，也是拍照录词的前提；
  **不配也完全能用**（自己写释义、用「新词：」邮件录词），只是没有这两项便利
- **数据是自己的**：SQLite 单文件 + 本地配置，不经过任何第三方服务

> 邮件长什么样：打开 [`docs/sample-review.html`](docs/sample-review.html) 看一眼（用假数据渲染的）。

![python](https://img.shields.io/badge/python-3.10%2B-2f5bd7)
![deps](https://img.shields.io/badge/dependencies-none-2ea44f)
![license](https://img.shields.io/badge/license-MIT-2ea44f)

---

## 快速开始（5 分钟）

```bash
git clone https://github.com/<your-name>/cet4-words.git
cd cet4-words
cp config.example.json config.json      # Windows: copy config.example.json config.json
```

**1. 填邮箱**（必做）

打开 `config.json`，改这四个：

```json
"sender": "you@example.com",       // 用哪个邮箱发（也是收件箱）
"auth_code": "邮箱授权码",          // 不是登录密码！
"recipients": ["you@example.com"], // 发到哪（可以填自己）
"send_time": "07:30",              // 每天几点发
```

- **QQ 邮箱**：设置 → 账号 → 开启「IMAP/SMTP 服务」→ 按提示发短信 → 得到 16 位授权码
- **163 邮箱**：设置 → POP3/SMTP/IMAP → 开启，`smtp_host` 改 `smtp.163.com`、`imap_host` 改 `imap.163.com`
- **Gmail**：`smtp.gmail.com:465` + 应用专用密码（`imap_host` 用 `imap.gmail.com`）

**2. 录入第一批词**

```bash
python vocab.py add "abandon v.放弃，抛弃" "benefit | /ˈbenɪfɪt/ | n.好处 v.受益"
# 或者把单词写进 inbox/today.txt（一行一个），然后
python vocab.py inbox
```

**3. 先预览，再试发**

```bash
python vocab.py today --preview    # 生成 out/review_YYYY-MM-DD.html，用浏览器打开看
python vocab.py today --send       # 真发一封到自己邮箱
```

**4. 让它每天早上自己发**

| 系统 | 做法 |
| --- | --- |
| Windows | `powershell -ExecutionPolicy Bypass -File scripts\windows\install-task.ps1` |
| Linux | `scripts/linux/crontab.example` 里的两行，或者 `cet4words.service` + `cet4words.timer` |
| macOS | `crontab -e`，写一行 `30 7 * * * cd ~/cet4-words && /usr/bin/python3 vocab.py daily` |
| 没有自己的电脑 | 见下面的说明和 [`docs/no-computer.md`](docs/no-computer.md) |

Windows 脚本会装**三重触发**（每天定时 + 每 20 分钟重试 15 小时 + 登录/解锁时），
因为电脑睡眠时 Windows 不会补跑错过的任务 —— 你一醒过来它就会补发，程序内部保证一天只发一封。

> **没有自己的电脑？** 也能用。可以让 **GitHub 的服务器免费帮你跑**（手机浏览器就能配完，一台电脑都不用开），
> 或者把**闲置的安卓旧手机 / 旧笔记本**当服务器。三条路和各自的坑都写在
> [`docs/no-computer.md`](docs/no-computer.md)，现成的 workflow 在
> [`docs/github-actions-daily.yml`](docs/github-actions-daily.yml)。

---

## 它是怎么工作的

```
你录入的词 ──► words.db（SQLite）──► 每天 07:30 挑出「今天到期」的 ──► 邮件（① 回忆 / ② 答案）
                    ▲                                                    │
                    └──────── 回执：忘了的退两档，其余升一档 ◄────────────┘
```

- `words.db` 里每个词有 `stage`（第几次复习）和 `next_review`（下次日期）；
- 「记得」→ `stage + 1`，间隔拉长；「忘记」→ `stage - 2`，明天再来；走完 7 个阶段标记为「已掌握」；
- 一天最多发 `daily_cap` 个词，超出的顺延到明天（避免一次砸 200 个）；
- 每封邮件只包含**今天真正发出去的那批词**，回执也只对这批生效 —— 积压没发的词不会被误算成「复习过」。

---

## 命令速查

```bash
python vocab.py add "abandon v.放弃"        # 录入（只写英文也行，配了 AI 会自动补全）
python vocab.py add --file 今天的单词.txt    # 从文件批量录入
python vocab.py inbox                       # 导入 inbox/ 里所有 txt（已导入过的跳过）
python vocab.py today                       # 终端里看今天的清单
python vocab.py today --preview             # 生成 HTML 预览（out/）
python vocab.py today --send                # 生成并发送邮件
python vocab.py daily                       # 定时任务用：today --send，一天只发一次
python vocab.py mail                        # 收信：读回执 / 新词 / 照片
python vocab.py photo 书页.jpg               # 从图片识别单词并录入
python vocab.py feedback --ask              # 交互式回执：只填没想起来的
python vocab.py feedback --forgot "abandon,benefit"
python vocab.py feedback --all-remembered
python vocab.py recount --date 2026-12-13 --forgot "assess"   # 补报/改错某天
python vocab.py mark --forgot "formation,reform"              # 手动把这几个词打回明天
python vocab.py enrich                      # 给缺信息的词补 AI 内容
python vocab.py status                      # 总览：词库量、阶段分布、打卡天数
python vocab.py list --due                  # 今天到期的词
python vocab.py list --upcoming             # 未来的复习安排
python vocab.py export                      # 导出 CSV
python vocab.py pause / resume              # 暂停 / 恢复自动发送
```

**单词格式**（越简单越好，程序自动识别）：

```
abandon | /əˈbændən/ | v. 放弃，抛弃     ← 最规范
abandon /əˈbændən/ v. 放弃，抛弃
abandon v. 放弃，抛弃
abandon                                   ← 只有单词也行
abandon, benefit, conflict                ← 一行多个纯单词也行
1. abandon v. 放弃                        ← 序号自动去掉
```

---

## 手机上的三种用法

程序会登录你的邮箱（IMAP）把回信读回来，规则见 `config.json` 里的 `mail_in_*`。

**① 回执：直接回复那封复习邮件**

```
忘记：abandon, benefit
```

或者**只回编号**（就是邮件 ① 区里的序号，打字最少）：

```
忘了 3 12 27
```

其余自动算记得；全都记得就回一行 `都记得`。程序会从引用的标题里认出「这是哪天的复习」，
隔一两天再回也不会算错天；引用的原文会自动忽略。

**② 录新词：发一封以 `新词：` 开头的邮件**

```
新词：
adopt
abandon v. 放弃
```

**③ 拍照片：把书页当附件发过来**（需要配 AI Key，见下面的「可选：AI 补全」）

用多模态模型把图里的单词 / 音标 / 释义读出来再入库（一封最多 4 张图，自动压到 1600px）。
只在「你自己发来的邮件」里找图，广告邮件配图不会送去识别；关掉：`mail_in_photos: false`。
没有 AI Key 时这一步会跳过 —— 用「新词：」邮件手打一样能录。

> 回信什么时候生效？电脑醒着时定时任务每 20 分钟收一次信；07:30 发信前也必收一次 ——
> 所以昨晚 11 点发的回执，今早那封邮件已经是按新进度排的。

---

## 配置项

| 键 | 说明 |
| --- | --- |
| `sender` / `sender_name` | 发件邮箱 / 显示的昵称 |
| `auth_code` | 邮箱授权码（也可用环境变量 `VOCAB_AUTH_CODE`） |
| `recipients` | 收件人，多个用数组 |
| `smtp_host` / `smtp_port` / `smtp_ssl` | 发信服务器 |
| `imap_host` / `imap_port` / `imap_ssl` | 收信服务器（不填会按 `smtp_host` 猜） |
| `send_time` | 每天几点发（`HH:MM`） |
| `daily_cap` | 每天最多发多少词（默认 60） |
| `vocab_target` | 目标词量，只用于邮件标题上的进度（默认 1800） |
| `new_per_day` | 每天新词目标，只用于邮件里的提示 |
| `intervals` | 复习间隔，默认 `[1,2,4,7,15,30,60]` |
| `exam_date` | 考试日期，邮件顶部显示倒计时 |
| `ai_*` | 见下一节；`ai_enabled: false` 或空 Key = 完全不用 AI |
| `mail_in_enabled` | 是否读邮箱里的回执/新词 |
| `mail_in_days` | 每次往回查几天 |
| `mail_in_throttle_min` | 自动任务里最密几分钟查一次邮箱 |
| `mail_in_photos` | 是否识别邮件里的图片 |
| `paused` | 暂停自动发送（手动 `today --send` 仍可用） |

---

## 可选：AI 补全与图片识别

**不用 AI 也能完整使用。** 必须填的只有邮箱授权码（免费）；`ai_api_key` 是可选增强：

| 有 AI Key | 没有 AI Key |
| --- | --- |
| 只发英文单词，自动补音标 / 词性 / 释义 / 例句 / 词根记忆法 | 录入时自己写释义（`abandon v.放弃`），音标可省略 |
| 拍单词表照片自动识别入库 | 用「新词：」邮件手打，或丢 txt 进 `inbox/` |
| 复习邮件里带例句和记忆法 | 只有你自己写的释义，其余功能一样 |

填法（任何 OpenAI 兼容接口都行，默认 DeepSeek）：

```json
"ai_base_url": "https://api.deepseek.com",
"ai_model": "deepseek-flash",
"ai_api_key": "sk-..."
```

- 只发英文单词 → 自动补音标、词性、中文释义、词根记忆法、例句（`ai_memory` / `ai_examples` 可关）
- `python vocab.py enrich` 给历史词补一遍；`--dry-run` 先看效果
- 拍照片录词也用这个 Key（多模态）；识别时默认关掉「思考」（`ai_vision_params`），
  一张 22 词的图约 600 token、2 秒；换的服务商不认这个参数会自动去掉重试

不想要 AI：`"ai_enabled": false`，或把 Key 留空 —— 录入、复习、发信、回执全都照常。

---

## 隐私

- 词库 `data/words.db`、配置 `config.json`、预览 `out/`、日志 `logs/` 都在本机，`.gitignore` 已排除；
- 邮件走你自己的邮箱账号，不经过第三方中转；
- 开了 AI 才会把「单词」或「图片」发给你配置的接口，接口地址自己改；
- `config.json` 里有授权码和 Key，**不要提交、不要发到群里**。

---

## 常见问题

**收不到邮件？** 先看 `logs/daily.log`；再查垃圾邮件；最常见是授权码填成了登录密码。

**早上没收到，中午才收到？** 电脑 07:30 在睡眠 —— Windows 不会为睡着的机器补跑任务，
所以脚本装了三重触发：一登录/一解锁/电脑醒着的下一个 20 分钟刻度就补发。

**SMTP / IMAP 登录失败？** 授权码不对，或邮箱没开 SMTP/IMAP 服务（QQ 邮箱是同一个开关）。

**手机回信了但进度没变？** `python vocab.py mail --dry-run` 看它认出了什么；
显示「这些词不在 X 月 X 日的清单里」说明拼写不一致或那天没发信。

**想换邮箱 / 换时间 / 换考试日期？** 改 `config.json`，重新装一次定时任务即可。

**复习量太大？** 调小 `daily_cap`；想放慢整体节奏，把 `intervals` 改成 `[1,3,7,15,30,60,90]`。

**数据在哪？怎么备份？** 全在 `data/words.db` 一个文件，复制走就是完整备份；也可以 `export` 成 CSV。

---

## 和其他背单词工具比

|  | 本项目 | Anki | 墨墨 / 百词斩 / 扇贝 | 其他开源桌面 SRS |
| --- | --- | --- | --- | --- |
| 形态 | **邮件**，不装 App、不注册 | 桌面 + 手机客户端 | 手机 App | 桌面程序 / PWA |
| 上手成本 | 填一个邮箱 | 装客户端、找牌组、配同步 | 注册、选词书 | 装程序、配环境 |
| 四六级词库 | 自己录 / 拍照识别 | 公共牌组，质量参差 | 官方词书，最省事 | 部分自带 |
| 复习节奏 | 1→2→4→7→15→30→60，可改 | 可调（FSRS / SM-2） | 厂商算法，不可改 | 多为 FSRS，可调 |
| 数据归属 | 一个 SQLite 文件，可拷可改 | 本地 + AnkiWeb | 厂商服务器 | 本地 |
| 打印成纸 | **邮件本身就是文档**，直接打印 | 要导出 | 不行 | 有限 |
| 手机离线 | 邮件可离线读 | 需同步 | 需联网 | 看实现 |

**一句话**：要更强的算法和现成词库 → 用 Anki / 墨墨；要**不装 App、数据在自己手里、还能被脚本改** → 用这个。
不吹"更好"，只做那些 App 做不了的形态。

## 项目结构

```
vocab.py                 # 全部逻辑（单文件，标准库）
config.example.json      # 配置模板
tests/test_parsing.py    # 解析逻辑单测（不联网）
scripts/windows/         # 计划任务 + 双击 bat
scripts/linux/           # cron / systemd 示例
docs/                    # 邮件预览、没有电脑怎么办、云端 workflow
.github/workflows/ci.yml # 3.10~3.13 上跑单测
```

**开发与测试**（零依赖，不需要装任何东西）：

```bash
python -m unittest discover -s tests -v   # 也可以 python -m pytest -q
python -m compileall -q vocab.py
```

## 贡献

欢迎 PR：保持**纯标准库**、单文件、中文注释的风格；改了解析逻辑请顺手补一条单测。
不想写代码也可以直接开 issue 说需求。

## 许可

[MIT](LICENSE)
