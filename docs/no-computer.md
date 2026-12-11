# 没电脑能用吗？—— 三种"不靠自己的电脑"的跑法

**先说结论**：这个程序要跑在一台**能执行 Python、并且到点在线**的设备上；
手机/平板只是客户端（收邮件、回邮件）。所以"只用一部手机"目前做不到，
但"不用自己的电脑"可以 —— 下面三种，按省事程度排。

| 你手头有什么 | 推荐 | 花钱 |
| --- | --- | --- |
| 一台都不多的学生 | **A. GitHub Actions**（云端免费跑） | 0 |
| 家里有闲置安卓旧手机 | **B. 旧手机 + Termux** | 0 |
| 有旧笔记本 / 家人电脑 | **C. 那台电脑插电放着** | 电费 |
| 愿意花十来块 | 学生云服务器（腾讯云/阿里云） | ¥10 左右 |

---

## A. GitHub Actions：不花钱，手机浏览器就能配完

思路：把代码放进一个**私有仓库**，让 GitHub 的服务器每天早上跑一次 `python vocab.py daily`，
跑完把词库提交回仓库。你只用自己的手机收发邮件，从不打开电脑。

1. 注册 GitHub，打开 **https://github.com/new/import**，填本项目的地址，
   仓库可见性选 **Private**，导入（几秒钟你就有一个自己的私有副本）。
   > 别直接 Fork：Fork 出来的仓库是**公开**的，你的词库会跟着公开。用 Import 才能选私有。
2. 进仓库 **Settings → Secrets and variables → Actions → New repository secret**，加三条：
   - `VOCAB_SENDER`：你的邮箱，例如 `you@qq.com`
   - `VOCAB_AUTH_CODE`：邮箱授权码（不是登录密码）
   - `DEEPSEEK_API_KEY`：（可选）AI Key，拍照录词要用
3. 把 [`github-actions-daily.yml`](github-actions-daily.yml) 的内容复制成仓库里的
   `.github/workflows/daily.yml`（网页版 **Add file → Create new file**，手机上也能做）；
4. 进 **Actions** 标签页 → 选 `daily-review` → **Run workflow** 手动跑一次；
5. 过几分钟看邮箱 —— 第一封复习邮件就到了；
6. 之后：**录入新词**就发一封「新词：」邮件，**回执**就回复复习邮件（和本地版完全一样）。

> **头两天别以为坏了**：第 1 天配好 → 发一封「新词：」邮件 → 第 2 天 07:30 那次运行把词录入词库
> → 第 3 天早上才收到第一封复习邮件（新词的第一次复习本来就排在"第二天"）。
> 想确认它真的在跑：Actions 页面点开每次运行看日志，`status` 一样的输出都在里面。

想改每天的发送时间，就改 workflow 里的 `cron`（注意是 **UTC**，北京时间 07:30 = `30 23 * * *`）。

**这条路要接受的三个坑**：

- **不准点**：GitHub 的 cron 常见晚 5～30 分钟，高峰期更久；
- **可能被风控**：Actions 跑在境外机房，QQ 邮箱从境外 IP 登录 SMTP/IMAP 有时会被拦或要求验证；
- **仓库要求私有**：词库会跟着提交进仓库；仓库连续 60 天没有提交，GitHub 会自动停掉定时任务
  （每月随便改个字、或者手动 Run 一次就能续上）。

---

## B. 闲置安卓手机 + Termux：一次配好，之后完全不用电脑

把旧手机插着电、连着 Wi-Fi 当成一台小服务器。**注意：苹果手机做不到**（iOS 不允许后台常驻定时任务）。

1. 装 **Termux**（从 [F-Droid](https://f-droid.org/packages/com.termux/) 装，别用 Play 商店那个老版本）；
2. 在 Termux 里：

```bash
pkg update && pkg install python git cronie nano -y
termux-wake-lock                     # 让系统别休眠它
git clone https://github.com/<你>/cet4-words.git
cd cet4-words
cp config.example.json config.json
nano config.json                     # 填 sender / auth_code / recipients（可选 ai_api_key）
python vocab.py add "abandon v.放弃" # 先塞几个词试试
python vocab.py today --send         # 当场发一封，确认能用
```

3. 加定时任务（`crond` 由 cronie 提供）：

```bash
crontab -e
# 写入两行（改成你的路径），保存退出：
30 7 * * *  cd ~/cet4-words && python vocab.py daily >> logs/cron.log 2>&1
*/20 * * * * cd ~/cet4-words && python vocab.py mail  >> logs/cron.log 2>&1
```

4. 手机设置里给 Termux **关闭电池优化 / 允许后台运行**，并把它设成"不省电"。

**坑**：安卓的省电策略仍然可能杀掉它，表现为某天没收到邮件；发现后打开 Termux 敲一次 `crond`
就好。所以它适合"有闲置手机、愿意偶尔看一眼"的人，不适合"完全不想管"的人。

---

## C. 有旧笔记本 / 家人的电脑

那就不是在手机上跑，只是把"跑"这件事交给那台机器，你继续用手机收发邮件：

- Windows：`powershell -ExecutionPolicy Bypass -File scripts\windows\install-task.ps1`
- Linux/macOS：`scripts/linux/crontab.example` 里的两行

只要那台电脑**插着电、不睡眠**（Windows 在电源设置里把"睡眠"改成"从不"），就到点会发。

---

## 不适合的做法（别踩）

- **网吧 / 学校机房**：关机就没了，还带不动你的邮箱授权码；
- **手机上的"定时任务"类 App**：大多只是闹钟提醒，不会真的跑 Python；
- **把授权码发给我或者别人**：那是你邮箱的完整控制权，谁拿到都能发信、读信。

---

## 给项目作者的备注

如果目标用户是"只有手机的学生"，README 的第一屏就该写清楚这一点，
并且默认把 **A 方案**做成"5 分钟能跑起来"的样子（Fork → 加 3 个 Secret → Run）。
本项目已经把这条路需要的东西都准备好了：`vocab.py` 支持用
`VOCAB_SENDER` / `VOCAB_RECIPIENTS` / `VOCAB_AUTH_CODE` / `DEEPSEEK_API_KEY`
环境变量配置，不需要在云端放任何带密钥的文件。
