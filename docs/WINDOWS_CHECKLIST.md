# Windows 上跑起来 — 逐条检查清单

> 配套文档：[docs/WINDOWS.md](WINDOWS.md) 说的是「Windows v1 有什么、缺什么」；
> 这份清单说的是「在你这台机器上，从零到能出卡，一条条怎么确认」。
> 每一条都是三件套：**命令** → **该看到什么** → **不对时看哪里**。
> 走完不用回去翻 WINDOWS.md 猜。

对象是一台普通的 Windows 11 家用机（本清单在 zh-CN / Windows 11 / Python 3.13 /
Windows PowerShell 5.1 上实测过）。全程**不需要管理员**：任务是当前账户自己的
（`<UserId>` 已写进模板），不弹 UAC。

**先设一个变量，后面所有命令都用它**，这样这份清单在别人的机器上也照跑不误
（下文出现的具体路径都是实测那台机器的，仅作示例）：

```powershell
$REPO = 'C:\Users\carol\Projects\zelin-ai-assistant'   # 换成你自己的 checkout
cd $REPO
```

每开一个新 PowerShell 窗口都要重设一次——`$REPO` 不跨会话。

## 图例

| 标记 | 含义 |
|---|---|
| **[CI]** | CI 已经验过这块逻辑，真机上基本只是复核一眼 |
| **[真机]** | CI 碰不到，必须在这台机器上亲手确认 |
| **[真机·高风险]** | 三个已知会静默失败的点。跳过这三条 = 装完看着正常、实际什么都不干 |

三个高风险点分别是 **4.3**（Task Scheduler
最小环境里能不能找到 `claude`）、**4.6**（崩溃后能不能自己回来）、
**4.7**（开机 / 登录后能不能自动触发）。

---

## 0. 开始之前 — 确认你手上是这份代码

本清单描述的行为来自 `windows-integration` 分支。`main` 上没有这些修复，照着这份
清单跑 `main` 会在第 3 步就对不上。

```powershell
cd $REPO
git branch --show-current
git log --oneline -1
git status --short
```

**该看到**：分支是 `windows-integration`（或从它切出来的分支）；`git log` 至少到
`0998b32 windows: doctor reported all six tasks unregistered while they were running`；
`git status` 干净。

**不对时**：`git checkout windows-integration`。如果你的工作区里还有没提交的
Windows 改动，先提交或 stash——半新半旧的树最难排查。

- [ ] **0.1** 分支和 HEAD 对上了

---

## 1. 前置环境

### 1.1 [真机] Python 能被找到，而且找到的是**你以为的那个**

```powershell
py -3 -c "import sys; print(sys.executable)"
python -c "import sys; print(sys.executable)"
```

**该看到**：`py -3` 打出一个真实的安装路径，例如
`C:\Users\carol\AppData\Local\Programs\Python\Python313\python.exe`。

**很可能两条命令答案不一样**，这是 Windows 常态，不是故障：裸 `python` 经常解析到
Microsoft Store 的转发 shim（路径里带 `WindowsApps\PythonSoftwareFoundation...`）。
`install.ps1` 优先用 `py -3`，并把它的 `sys.executable` 钉进 `config\runtime.json`，
所有任务和 doctor 都用这一个。**你自己手敲命令时也用 `py -3`**，别混用——
两个 Python 各装各的包，`1985431` 那次装不上就是因为 `py -3` 那个没有 PyYAML。

**不对时**：两条都找不到 → `winget install Python.Python.3.12`，装完重开 PowerShell。

- [ ] **1.1** `py -3` 能跑，路径记下来

### 1.2 [真机] PyYAML 在**那个** Python 里

```powershell
py -3 -c "import yaml; print(yaml.__version__)"
```

**该看到**：一个版本号。

**不对时**：`py -3 -m pip install --user pyyaml`。（`install.ps1` 也会自己试着装。）

- [ ] **1.2** PyYAML 可导入

### 1.3 [真机] git 和 claude 在 PATH 上

```powershell
git --version
(Get-Command claude).Source
claude --version
```

**该看到**：`claude` 指向一个真实可执行文件，例如
`C:\Users\carol\.local\bin\claude.EXE`；版本号打得出来。

**不对时**：装 [Claude Code](https://code.claude.com/docs/en/setup)。装完**重开
PowerShell** 再验一次——PATH 变更不会进已经开着的窗口。

- [ ] **1.3** `claude --version` 有输出

### 1.4 [真机·高风险的前置] `claude --dangerously-skip-permissions` 交互接受过一次

```powershell
claude --dangerously-skip-permissions
```
（跑起来后接受免责声明，然后 `/exit`。这条**只需要做一次**，是一次性的机器状态。）

**该看到**：接受过之后，后台派发才能用 `--bg`。

**不对时 / 没做的后果**：每一次派发都失败，卡片停在运行中，actd 无限重试。这不是
假想——`b7667c0` 那台机器上每张卡都失败了 49 次，而 doctor 当时还报
"pipeline looks healthy"。现在 doctor 会指出来（见 3.3 的 `dispatch` 行），但先做
掉更省事。

- [ ] **1.4** 免责声明接受过

### 1.5 [真机] ExecutionPolicy 不挡路

```powershell
Get-ExecutionPolicy -Scope CurrentUser
```

**该看到**：`RemoteSigned` 或 `Unrestricted` 都行。**`Restricted` 也没关系**——
本清单里所有调 `install.ps1` 的命令都带 `-ExecutionPolicy Bypass`，绕开策略，
不需要你去改机器级设置。

- [ ] **1.5** 知道自己的策略是什么（不需要改）

### 1.6 [真机] gh（可选，只影响草稿 PR 交付）

```powershell
gh auth status
```

**该看到**：`Logged in to github.com as ...`。

**不对时**：`gh auth login`。不装也能跑，卡片会以本地分支形式交付，不开 PR。

- [ ] **1.6** gh 已登录，或明确决定不用

---

## 2. 配置与密钥

### 2.1 [真机] config.yaml 存在

```powershell
cd $REPO
Test-Path config.yaml
```

**该看到**：`True`。没有的话 `install.ps1` 会从 `config.example.yaml` 复制一份，
**不会覆盖已有的**。

- [ ] **2.1** config.yaml 在

### 2.2 [真机] config\runtime.json 是**无 BOM** 的 JSON

```powershell
py -3 -c "import json; print(json.load(open(r'config\runtime.json'))['python'])"
```

**该看到**：打出 1.1 里那个 Python 绝对路径。

**不对时**：如果报 `Unexpected UTF-8 BOM`，说明这文件是用 `Set-Content -Encoding UTF8`
写的——PowerShell 5.1 的 UTF8 带 BOM，`json.load()` 直接拒收，doctor 会报
"runtime.json points at a non-executable python (empty)"。重跑 `install.ps1` 即可，
它用 `WriteAllText` + `UTF8Encoding($false)` 写（这是 5.1 里唯一无 BOM 的写法）。

- [ ] **2.2** runtime.json 解析得出来，路径对

### 2.3 [真机] config\secrets 权限收紧了

```powershell
icacls config\secrets
```

**该看到**：只有当前用户一条，形如 `LAPTOP-XXXX\carol:(OI)(CI)(F)`，没有
`BUILTIN\Users`、没有 `NT AUTHORITY\Authenticated Users`。

**注意**：NTFS 上**没有** POSIX `0600`。贴好 key 之后（2.4）doctor 会报
`[ ok ] anthropic key: config/secrets/anthropic-api-key.txt (NTFS ACL; no POSIX 0600)`
——那是 **ok 行**，不是 warn：Windows 上 doctor 根本不查 mode 位（查了必然误报），
改看 ACL。看到这行就是对的。

- [ ] **2.3** secrets 目录只有你能读

### 2.4 [真机] Anthropic key 必须是**文件**，而且不能带 BOM

Task Scheduler 的会话读不到你终端里的订阅登录态（跟 launchd / systemd 一样），
所以后台跑的东西必须有个 key 文件。

写（**别用 `Set-Content -Encoding UTF8`，会加 BOM**）：

```powershell
[System.IO.File]::WriteAllText(
  "$REPO\config\secrets\anthropic-api-key.txt",
  "sk-ant-你的key",
  (New-Object System.Text.UTF8Encoding($false)))
```

验：

```powershell
py -3 -c "from act.lib import secrets; k = secrets.read_secret('anthropic-api-key.txt'); print(repr(k[:7]) if k else 'MISSING')"
```

**该看到**：`'sk-ant-'`。打出 `MISSING` = 文件不存在或是空的。

**不对时**：如果打出 `'\ufeffsk-ant'`，就是 BOM 混进了 key 值——读 key 的代码用
`encoding="utf-8"`（不是 `utf-8-sig`），BOM 会跟着 key 一起发出去，表现是莫名其妙的
401，跟"key 写错了"长得一模一样。用上面的 `WriteAllText` 重写一遍。

- [ ] **2.4** key 文件在，前 7 个字符干净

### 2.5 [真机] config.yaml 里的路径在这台机器上真的存在

doctor 会替你查 Obsidian vault，但只有 vault 这一个。其余路径自己扫一眼。

```powershell
py -3 -c "import yaml; c = yaml.safe_load(open('config.yaml', encoding='utf-8')); print(c.get('sources'))"
```

**该看到**：里面的路径都是 Windows 路径且真实存在。

**不对时**：路径不存在的雷达**静默扫不到东西**，不报错。改 config.yaml 或建目录。

- [ ] **2.5** 路径核对过

---

## 3. 安装

### 3.1 [真机] 跑 install.ps1

```powershell
cd $REPO
powershell -ExecutionPolicy Bypass -File install.ps1
```

**该看到**（五段，每段都是 `[ ok ]` 为主）：

```
==> 1. dependencies
==> 2. config.yaml + config\runtime.json + secrets
==> 3. state directories
==> 4. Task Scheduler tasks (actd + web dashboard + radar/digest)
==> 5. post-install diagnostics (python -m act.doctor)
```

第 4 段必须出现**六行** `registered \ZelinAIAssistant\<名字>`，外加两行
`started \ZelinAIAssistant\actd` / `webui`。

**不对时**：见 **附录 A** 的前四条——那四条是这个脚本在真机上真实
踩过的坑（`1985431` / `3ae5ffc`），现在都修了，如果还复现说明你跑的是旧代码，回 0.1。

脚本是幂等的，随便重跑。

- [ ] **3.1** install.ps1 跑完，六个任务都 registered

### 3.2 [真机] 复跑体检

```powershell
powershell -ExecutionPolicy Bypass -File install.ps1 --check
```

`--check` 只跑 `python -m act.doctor`，什么都不改，退出码 = FAIL 的条数。

- [ ] **3.2** `--check` 能独立跑

### 3.3 [真机] 逐行对照 doctor 的输出

这台机器上的实测输出（`--fast` 跳过一次 live claude 调用，快）。注意这是**还没做
2.4 / 2.5** 时的样子，所以有两条 warn：

```
act.doctor - home: C:\Users\carol\Projects\zelin-ai-assistant
[ ok ] AIASSISTANT_HOME: C:\Users\carol\Projects\zelin-ai-assistant
[ ok ] claude CLI: C:\Users\carol\.local\bin\claude.EXE (2.1.241 (Claude Code))
[ ok ] daemon claude: ... - same as your login shell        <- 高风险点 4.3 的自动版
[ ok ] daemon python: ...\Python313\python.exe (Python 3.13, PyYAML importable)
[ ok ] config.yaml: ...
[warn] anthropic key: no key file - headless claude ... (subscription-auth mode)
       fix: paste your API key in the app's Settings window (...)
[ ok ] state dirs: ... writable
[ ok ] dispatch: no card stuck dispatching                  <- 见下面一段
[ ok ] actd: running
[ ok ] gmail-radar: registered (ready)
[ ok ] obsidian-radar: registered (ready)
[ ok ] slack-radar: registered (ready)
[ ok ] webui: running
[ ok ] weekly-digest: registered (ready)
[ ok ] dashboard: fresh (generated 4s ago)
[warn] obsidian vault: sources.obsidian_raw does not exist (...) - radar scans nothing, silently
       fix: create the folder or fix the path in config.yaml
[ ok ] gh CLI: ... (authenticated)

15 ok / 2 warn / 0 fail - pipeline looks healthy
```

（doctor 建议里提到的"app's Settings window"是 macOS 的说法，Windows 上没有那个
窗口——对应操作就是 2.4 那条写文件的命令。）

**该看到**：`0 fail`。上面那两条 warn 都是"你还没配"，不是坏了：
`anthropic key`（还没贴，见 2.4）和 `obsidian vault`（路径不存在，见 2.5）。
**2.4 和 2.5 都做完之后这两条会各自变成 `[ ok ]`，warn 计数归零**——如果贴了 key
之后 `anthropic key` 还是 warn，回 2.4 查 BOM。

**`dispatch` 这行要过一阵才有意义**：它读的是注册表里已有卡片的
`execution.last_error` / `dispatch_attempts`，只有当某张卡**已经失败 3 次以上**才会
翻成 FAIL。所以刚装完还没出过卡时它必然是 `ok`——1.4 没做的话，要等到第 5 章冒烟
批准了第一张卡之后，这一行才会变红并直接告诉你原因。

**不对时**：doctor 每一行自带 `fix:` 那一行，照着做。六个任务里任何一个报
`not registered` 但 `Get-ScheduledTask` 又明明看得到它 → 回 0.1，你跑的是
`0998b32` 之前的代码（那版 doctor 在中文 Windows 上解析不了 `schtasks` 的本地化
字段名，会把六个全报成没注册）。

- [ ] **3.3** doctor `0 fail`

---

## 4. 六个计划任务

### 4.1 [真机] 六个都注册在 `\ZelinAIAssistant\` 下

```powershell
Get-ScheduledTask -TaskPath '\ZelinAIAssistant\' | Select-Object TaskName, State
```

**该看到**：正好六行。

```
TaskName         State
--------         -----
actd             Running
gmail-radar      Ready
obsidian-radar   Ready
slack-radar      Ready
webui            Running
weekly-digest    Ready
```

`actd` / `webui` 是常驻的，必须 `Running`；四个雷达是定时触发的，平时 `Ready`
就是对的（`Ready` = 已注册待触发，不是"没在跑"）。

- [ ] **4.1** 六个都在，两个 Running 四个 Ready

### 4.2 [真机] 两个常驻进程真的存在

```powershell
Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" | Select-Object ProcessId, CommandLine
```

**该看到**：两行，命令行分别以 `act.actd` 和 `act.webui` 结尾，可执行文件是
**`pythonw.exe`**（不是 `python.exe`，也不是 `powershell.exe`）。

**为什么必须是 pythonw**：`python.exe` / `powershell.exe` 都是控制台子系统程序，
每次任务触发都会在桌面上弹一个黑框。雷达 3/5/30 分钟一次 = 一小时闪好几次。
`pythonw.exe` 是同一个解释器的 GUI 子系统版本，不分配控制台，所以闪不起来。
看到 `powershell.exe` = 你跑的是 `a46655c` 之前的代码。

- [ ] **4.2** 两个 pythonw 进程在

### 4.3 [真机·高风险] 任务里的 `claude` 和你终端里的是同一个

这是 3 号移植风险。Task Scheduler 的环境是**最小环境**，不继承你登录 shell 的
PATH。任务模板因此把 `claude` 所在目录显式排在 PATH 最前（跟 launchd plist /
systemd unit 里的同一个守卫）。这个守卫错了，症状是**雷达完全没输出、派发失败**，
而且不报错。

手工看任务里那个目录：

```powershell
(Get-ScheduledTask -TaskPath '\ZelinAIAssistant\' -TaskName actd).Actions |
  Select-Object Execute, Arguments | Format-List
```

（`Format-List` 不能省：只选两个属性时 PowerShell 5.1 会按**表格**渲染，而
`Arguments` 比控制台宽，会被截断——正好把你要核对的那个目录截掉。）

**该看到**：

```
Execute   : C:\Users\carol\AppData\Local\Programs\Python\Python313\pythonw.exe
Arguments : -m act.lib.winlaunch "C:\Users\carol\Projects\zelin-ai-assistant" "C:\Users\carol\.local\bin" act.actd
```

第二个引号参数（这里是 `C:\Users\carol\.local\bin`）必须等于
`Split-Path -Parent (Get-Command claude).Source`。

**自动版**：doctor 的 `daemon claude` 那行做的就是这件事——它从这个参数里读出目录、
在那条 PATH 上解析 `claude`、跟你 shell 里的比对版本。看到
`daemon claude: ... - same as your login shell` 就过了。

**不对时**：机器上有两个 claude 装，且旧的排在前面。删掉旧的，然后重跑
`install.ps1`（它会用当前 shell 的 claude 目录重新渲染任务）。

- [ ] **4.3** 任务 PATH 里的 claude 目录 = 你 shell 里的

### 4.4 [真机] 手动触发一个雷达，能出结果

```powershell
Start-ScheduledTask -TaskPath '\ZelinAIAssistant\' -TaskName gmail-radar
Get-ScheduledTaskInfo -TaskPath '\ZelinAIAssistant\' -TaskName gmail-radar |
  Select-Object TaskName, LastRunTime, LastTaskResult, NextRunTime
```

**该看到**：`LastRunTime` 是刚才，`LastTaskResult` 是 **0**。

**不对时**：`LastTaskResult` 非 0 → 去看日志（4.8）。没配 Gmail 应用密码的话雷达会
**静默 no-op 并正常退出 0**，这也是对的，见 `docs/GMAIL_SETUP.md`。

- [ ] **4.4** 手动触发 `LastTaskResult = 0`

### 4.5 [真机] 定时重复真的在触发

```powershell
Get-ScheduledTask -TaskPath '\ZelinAIAssistant\' | Get-ScheduledTaskInfo |
  Select-Object TaskName, LastRunTime, LastTaskResult, NextRunTime | Format-Table -AutoSize
```

**该看到**：**六个的 `NextRunTime` 都不为空**，且间隔符合各自的周期
（slack 3 分 / gmail 5 分 / obsidian 30 分 / weekly-digest 每小时醒一次 / 两个常驻 1 分）。

```
TaskName       LastRunTime        LastTaskResult NextRunTime
--------       -----------        -------------- -----------
obsidian-radar 2026/8/24 17:00:01              0 2026/8/24 17:30:00
slack-radar    2026/8/24 17:00:01              0 2026/8/24 17:03:00
actd           2026/8/24 17:02:01         267009 2026/8/24 17:03:00
weekly-digest  2026/8/24 17:00:01              0 2026/8/24 18:00:00
gmail-radar    2026/8/24 17:00:01              0 2026/8/24 17:05:00
webui          2026/8/24 17:02:01     2147946720 2026/8/24 17:03:00
```

**两个吓人但正常的返回码**，别去"修"它们：

| 值 | 十六进制 | 意思 |
|---|---|---|
| `267009` | `0x00041301` | The task is currently running。常驻任务正在跑，正常。 |
| `2147946720` | `0x800710E0` | The operator or administrator has refused the request。1 分钟的重复触发想再起一个实例，`MultipleInstancesPolicy=IgnoreNew` 把它挡了。**这正是保活机制在工作**，见 4.6。 |

**不对时**：`NextRunTime` 全空 = 你跑的是 `2aeb143` 之前的代码。那版模板只有
`<LogonTrigger>`，而登录触发器只在**真的发生一次登录事件**时才武装——在已经开着的
会话里注册任务，六个全都排不上队，永远不触发。现在每个模板还多带一个
`StartBoundary` 在过去的 `<TimeTrigger>`，注册当场就武装。回 0.1 换代码，重跑
`install.ps1`。

- [ ] **4.5** 六个 `NextRunTime` 都有值

### 4.6 [真机·高风险] 杀掉 actd 后它自己回来

这一条原本是移植时最担心的：`RestartOnFailure` 比 launchd `KeepAlive` / systemd
`Restart=always` 弱，因为 Task Scheduler 只重启它**认为失败**（非 0 退出）的任务，
退出码 0 的常驻进程不会被拉起来。**实测下来结论更好**：真正干保活的根本不是
`RestartOnFailure`，是 `<TimeTrigger>` 每分钟触发一次配合
`MultipleInstancesPolicy=IgnoreNew`——活着就跳过（记一条 `0x800710E0`），
死了就重新拉起来。跟退出码无关。

自己验：

```powershell
$old = (Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" |
        Where-Object { $_.CommandLine -like '*act.actd*' }).ProcessId
"old PID: $old"
Stop-Process -Id $old -Force
Start-Sleep -Seconds 75
Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" |
  Where-Object { $_.CommandLine -like '*act.actd*' } |
  Select-Object ProcessId, CommandLine
```

**该看到**：一个**新的** PID，命令行还是 `act.actd`。实测在这台机器上是 **11 秒**
回来的（杀在 17:01:51，17:02:02 新进程起来）——上限是下一个整分钟，所以等 75 秒
一定够。

**不对时**：超过 2 分钟没回来 → 看 `state\actd.tasksched.log`（4.8），大概率是它一起来
就崩，然后被 `IgnoreNew` 掩盖成"看起来在重试"。

- [ ] **4.6** 杀掉后 ≤75 秒自己回来

### 4.7 [真机·高风险] 开机不用手动点任何东西

这一条**没法在不重启的情况下确认**，必须真的登出或重启一次。

**要点：登录后立刻查，别等。** 两个触发器都会让常驻任务起来，等满一分钟的话
`<TimeTrigger>` 就把 `<LogonTrigger>` 的失效盖住了，你分不出是哪个在干活。

```powershell
# 重启（或注销再登录）。登录后马上开 PowerShell，在第一分钟内跑：
Get-ScheduledTask -TaskPath '\ZelinAIAssistant\' | Select-Object TaskName, State
# 然后等满 1 分钟再跑一次：
Get-ScheduledTask -TaskPath '\ZelinAIAssistant\' | Select-Object TaskName, State
cd $REPO            # 新开的 shell 起点是 C:\Users\<你>，不 cd 进仓库 -m act.doctor 找不到 act 包
py -3 -m act.doctor --fast
```

**该看到**：

| 第一次（登录后几秒） | 第二次（1 分钟后） | 结论 |
|---|---|---|
| actd/webui `Running` | `Running` | ✅ 两个触发器都好 |
| `Ready` | `Running` | ⚠️ `<LogonTrigger>` 没起作用，靠 `<TimeTrigger>` 兜着。能用，但开机头一分钟是空窗 |
| `Ready` | `Ready` | ❌ 两个都没起来，看 4.8 的日志 |

doctor 最后要 `0 fail`。全程你没手动起过任何东西。

**不对时**：出现第二行的情况不阻塞日常使用，但请记一笔——`docs/WINDOWS.md` 的
"Needs a real Windows machine" 里 `LogonTrigger` 那半条就是靠这个测试结案的。

- [ ] **4.7** 重启后自动起来了

### 4.8 [真机] 日志在哪、怎么读

Task Scheduler 本身不给 stdout。`act/lib/winlaunch.py` 把两个流重定向到文件：

```powershell
Get-ChildItem state\*.tasksched.log | Select-Object Name, Length, LastWriteTime
Get-Content state\webui.tasksched.log -Tail 20 -Encoding utf8
```

**该看到**：`actd` / `webui` / `radar` / `radar_gmail` / `radar_slack` /
`weekly_digest` 各一个 `.tasksched.log`。（文件名取自**模块名**，不是任务名——
任务 `gmail-radar` 跑的是 `act.radar_gmail`，日志就叫 `radar_gmail.tasksched.log`。）

**必须带 `-Encoding utf8`**：日志是 UTF-8 写的，不带这个参数 PowerShell 5.1 会用
本地代码页（zh-CN 上是 cp936）去解，中文和破折号变乱码（`鈥?` 之类）。

**`actd.tasksched.log` 是 0 字节也正常**：actd 跑得顺时什么都不往 stdout 写。
它有内容通常意味着出事了。

**`webui.tasksched.log` 里的 traceback 不一定是问题**：
`ConnectionResetError: [WinError 10054]` 和 `Request timed out` 是浏览器关标签页时
掐断连接的正常噪音，不影响服务。真出事的样子是**日志停止增长**或反复同一个
traceback。

日志到 4MB 转一代（`.log.1`），只留一代——保活每分钟重试一次，崩溃循环会写得很快，
而 `.1` 保住的是**第一次**失败，那才是解释后面所有失败的那一条。

- [ ] **4.8** 六个日志文件在，能正确读出中文

### 4.9 [真机] 桌面上不再闪黑窗

装完之后**盯着桌面看 5 分钟**（slack 雷达 3 分钟一次，gmail 5 分钟一次，这段时间里
至少触发两次）。

**该看到**：什么都不闪。

**不对时**：还在闪 → 你跑的是 `a46655c` 之前的代码。回 0.1。

- [ ] **4.9** 五分钟内零黑窗

---

## 5. 端到端冒烟：出卡 → 审批 → 执行 → 草稿 PR

### 5.1 [真机] Web 面板能打开

面板 URL 由 webui 在启动时打进日志。日志是**追加**的，保活每重启一次就多一行,
所以要取**最后一条**，不是第一条——取第一条会读到某次早已死掉的实例的端口：

```powershell
Select-String -Path state\webui.tasksched.log -Pattern 'web dashboard on' |
  Select-Object -Last 1 | ForEach-Object { $_.Line }
```

**该看到**：`... web dashboard on http://127.0.0.1:8787`。端口默认 8787；被占用时
依次试 8787–8796（共 10 个候选），全占满才退到随机端口——**所以别硬记 8787，
以日志最后那行为准**。

```powershell
Invoke-WebRequest -Uri http://127.0.0.1:8787 -UseBasicParsing | Select-Object StatusCode
```

**该看到**：`200`。然后浏览器打开那个 URL，看板要渲染出来。

**不对时**：端口在 LISTEN 但页面打不开 → 见 **附录 A** 第 6 条
（Windows 的 `SO_REUSEADDR` 允许第二个实例盖在第一个上面，`e5e87f8` 修的就是这个）。

- [ ] **5.1** 面板 HTTP 200，浏览器里能看到看板

### 5.2 [真机] 快速捕获出一张卡

面板上的快速捕获输入框敲一句话回车。或者直接写 inbox 文件（等价，契约 §10）：

```powershell
$id = [guid]::NewGuid().ToString()
$ts = (Get-Date).ToString('yyyy-MM-ddTHH:mm:ss')
$body = @{ action = 'capture'; text = 'windows 清单冒烟测试'; ts = $ts } | ConvertTo-Json -Compress
[System.IO.File]::WriteAllText(
  "$REPO\state\inbox\capture-$id.json",
  $body, (New-Object System.Text.UTF8Encoding($false)))
```

**该看到**：几秒内 `state\inbox\capture-*.json` **消失**（actd 读完就删），随后面板上
出现一张标题是那句话的卡，先是"扩写中"，一两轮后变成待审批的提案卡。

**不对时**：文件一直不消失 = actd 没在消费 inbox。回 4.2 / 4.6，看
`state\actd.tasksched.log`。

- [ ] **5.2** 卡片出来了

### 5.3 [真机] 批准

面板上点批准。

**该看到**：卡片进入运行中。

**不对时**：卡片停在运行中不动 → `py -3 -m act.doctor --fast`，看 `dispatch` 那行。
`FAIL ... dispatch_attempts` 多半是 1.4 没做。

- [ ] **5.3** 批准动作被消费

### 5.4 [真机] executor 真的派发出去了

```powershell
py -3 -m act.doctor --fast
```

**该看到**：`[ ok ] dispatch: no card stuck dispatching`。

- [ ] **5.4** 没有卡卡在派发

### 5.5 [真机] 交付物落地

代码类卡片交付一个草稿 PR（需要 1.6 的 gh）；写作类卡片交付一段 `FINAL DRAFT`。

**该看到**：面板上卡片进入待验收，带交付链接或正文。

**不对时**：写文件报"文件被占用" → 见 **附录 A** 第 5 条。

- [ ] **5.5** 拿到交付物

### 5.6 [真机] dashboard 是新鲜的

```powershell
py -3 -m act.doctor --fast
```

**该看到**：`[ ok ] dashboard: fresh (generated Ns ago)`，N 是个位数。
`stale (generated N min ago)` = actd 没在写，面板给你看的是旧数据。

- [ ] **5.6** dashboard fresh

---

## 6. 通知

### 6.1 [真机] WinRT toast 真的弹

```powershell
py -3 -c "from act.lib import platform; print(platform.notify_user('Zelin AI Assistant', 'checklist toast test'))"
```

**该看到**：右下角弹出一条通知，命令打印 **`True`**。
（本清单在这台机器上实测通过。）

**不对时**：打印 `False`，或者打印 `True` 但没看见 —— 两种情况分开处理：

- 打印 `False` → PowerShell 起 WinRT toast 失败了。某些 Windows 版本要求注册
  AppID 才给弹。
- 打印 `True` 但没看见 → 先去 设置 → 系统 → 通知，确认**专注助手 / 免打扰没开**，
  且 PowerShell 允许发通知。

- [ ] **6.1** toast 弹出来了

### 6.2 [真机] 弹不出来时，降级通道是通的

toast 不是唯一通道，`notify_user()` 失败只返回 `False`，不会中断任何调用方。所以
6.1 挂了不是阻塞项，但你得确认另外两条路能用：

- **Slack 自 DM**：手机上收得到通知消息；对通知消息回 `批准 R-xxx` 能审批。
  （配置见 `docs/SLACK_SETUP.md`。）
- **面板红点**：Web 面板上待审批数量的角标。

**该看到**：至少这两条里有一条你真的会看见。

- [ ] **6.2** 有一条降级通道确认可用

---

## 附录 A：症状 → 处理速查

按"你会先看到什么"排序。

| # | 症状 | 处理 |
|---|---|---|
| 1 | `install.ps1` 跑到 PyYAML 检查那步直接退出，不走下面的"attempting install" 分支 | PowerShell 5.1 把原生命令的 stderr 包成 `NativeCommandError` 并被 `$ErrorActionPreference='Stop'` 提升为终止错误，`2>$null` 也挡不住（记录在重定向之前就生成了）。已由 `Invoke-Native` 修掉（`1985431`）。还复现 = 旧代码，回 0.1。 |
| 2 | doctor 报 `runtime.json points at a non-executable python (empty)` | runtime.json 带了 UTF-8 BOM。见 2.2。 |
| 3 | 注册任务报 `The task XML is malformed. (1,40)::Error: cannot switch encoding` | XML 声明说 UTF-8，但 Task Scheduler 要 UTF-16（第 40 列正好是 `encoding=` 的位置）。渲染器现在写 UTF-16 并同步改声明（`3ae5ffc`）。 |
| 4 | 六个任务全部 `Access is denied.` | `<LogonTrigger>` 没带 `<UserId>` = "任何用户登录时"，那是全机任务，要管理员。模板现在在触发器和 principal 两处都填 `@USER_ID@`，普通用户零 UAC 装完（`3ae5ffc`）。 |
| 5 | 写文件报 `PermissionError` / "文件正被另一个进程使用" | Windows 的 `MoveFileEx` 需要目标的 DELETE 权限，而 CPython 的 `open()` 不带 `FILE_SHARE_DELETE`，所以只要有别人（另一个写者、一个正在读的读者、Defender 正在扫）握着目标文件，`os.replace` 就抛。已由 `platform.atomic_replace()` 带重试收口全部 15 个原子写点（`8fbef2f`）。偶发一次不用管；持续复现看是不是有杀软锁着 `state\`。 |
| 6 | 端口在 LISTEN，但面板打开是空的 / 请求打到了另一个实例 | Windows 的 `SO_REUSEADDR` 语义比 POSIX 宽得多：它允许一个进程绑到另一个进程正在监听的端口上，`bind()` 成功、端口回退逻辑因此永不触发，新实例以为自己拿到了 8787，实际还是老实例在应答。浏览器看到的是"起得好好的、就是不干活"（页面本身不校验 token，token 是服务端注入进 HTML 的）；当时真正炸出 401 的是测试套——它绑在你正在跑的 webui 上，拿着另一个 token 说话。已在 Windows 上关掉（`e5e87f8`）。先用 4.2 那条 `Win32_Process` 命令确认 `act.webui` 只有一个进程。 |
| 7 | 雷达跑完 `LastTaskResult=0` 但一张卡都不出；派发失败 | 两个最常见原因，按顺序查：① **PATH 找不到对的 claude**（4.3）；② **子进程输出解码丢失**——`subprocess.run(text=True)` 默认用本地代码页解码，zh-CN 上是 cp936，而 claude/git/gh 都发 UTF-8，解码在 reader 线程里抛异常且**不向上传播**：`run()` 正常返回、`returncode=0`、`stdout` 是**空字符串**。整条链路 rc=0、无报错、什么都不干。26 个文本模式调用点里，驱动 claude/git/gh 的那 25 个现在显式用 utf-8；第 26 个（`platform._run`）驱动的是 schtasks 这类 OS 工具，输出本来就是控制台代码页，所以它保留本地编码、只加了 `errors="replace"`（`8fd1771`）。 |
| 8 | doctor 报所有任务 `not registered`，但 `Get-ScheduledTask` 明明看得到 | `schtasks` 会**本地化字段名**（中文 Windows 上是 `任务名:` 而不是 `TaskName:`），解析器拿到空表。现在改用 `Get-ScheduledTask`（cmdlet 返回对象，属性名是 API 不是 UI 文本）（`0998b32`）。 |
| 9 | doctor 输出里出现 `anthropic key ... (NTFS ACL; no POSIX 0600)` | **正常，而且那是 `[ ok ]` 行不是 warn**。NTFS 没有 POSIX 权限位,`chmod 600` 在这里是空操作,所以 doctor 在 Windows 上跳过 mode 检查(否则必然误报),改看 ACL(2.3)。不用修。 |
| 10 | 控制台或日志里中文变乱码 | 读日志时带 `-Encoding utf8`（4.8）。 |
| 11 | `LastTaskResult` 是 `267009` 或 `2147946720` | **正常**，分别是"正在运行"和"已有实例、拒绝再起一个"。见 4.5 的表。 |

---

## 附录 B：哪些 CI 已经验过，哪些必须真机

### CI 已验（`.github/workflows/ci.yml`）

这些逻辑有测试守着，真机上基本只是复核一眼，出问题基本是代码没同步。

**但有一个要知道的前提**：`ci.yml` 里的 `windows-latest` job 目前是
`continue-on-error: true`（注释写明"INFORMATIONAL for now… 等 Windows 稳定跑绿再关掉"），
所以 Windows 那一路**跑红也不会挡 PR**。下面这些测试真正被强制执行是靠
ubuntu / macOS 两个 job（它们是纯字符串 / 纯 Python 逻辑，跨平台结果一致）。
换句话说：这些项**不是"Windows 上验过了"**，而是**"逻辑验过了，Windows 特有的
运行时行为仍然要靠下半节的真机项"**。

- 纯 Python 测试套（Python 3.9 + 当前版本）。POSIX 专有的检查（文件 mode、
  launchd/cron、`fcntl` flock）用 `sys.platform` / `os.name` / `try: import fcntl`
  自我保护并跳过，不是被删掉。
- **任务 XML 渲染**（`tests/test_taskscheduler_render.py`）：每个 `@TOKEN@` 都被替换、
  每个文件都是合法 XML、常驻任务带 `RestartOnFailure`、周期任务带正确间隔的
  `Repetition`、六个都带 `MultipleInstancesPolicy=IgnoreNew`、claude 目录排在任务
  PATH 最前。
- **PATH 守卫读得对**（`tests/test_doctor_windows_path_guard.py`）：拿**真实的**
  `act/tasksched` 模板渲染后喂给 doctor 的守卫，所以模板一改守卫不会被悄悄弄瞎。
- **OS seam**（`tests/test_platform_seam.py`）：`service_list_text()` 构造的 argv、
  `notify_user()` 构造的 WinRT toast argv（标题/正文按 PowerShell 单引号串转义）。
- **doctor 的 Windows 分支**（`tests/test_doctor.py::WindowsScheduledTasksDoctorTestCase`）：
  解析 `schtasks` 输出、macOS/Linux 专有检查在 Windows 上被条件排除。
- **没有新的控制台窗口**（`tests/test_no_console_window.py`）：走 `act/` 的 AST，
  强制每个 subprocess 调用点都带 `CREATE_NO_WINDOW` 且输出被完全重定向——新加的
  调用点没法悄悄把黑窗口带回来。

本清单写作时在这台机器上跑过：

```
python -m unittest tests.test_taskscheduler_render tests.test_doctor_windows_path_guard tests.test_platform_seam
    Ran 44 tests ... OK
python -m unittest tests.test_doctor
    Ran 42 tests ... OK (skipped=23)
python -m unittest tests.test_no_console_window
    Ran 7 tests ... OK
```

### 必须真机（`docs/WINDOWS.md` 的 "Needs a real Windows machine" 一节，逐条落到本清单）

| WINDOWS.md 原项 | 本清单对应 | 现状 |
|---|---|---|
| `Register-ScheduledTask` 真的能载入 XML | 3.1 / 4.1 | ✅ 本机验过：六个全注册 |
| `LogonTrigger` 登录时起 actd/webui | 4.7 | ⚠️ 需要真重启一次——**本清单未验** |
| `Repetition` 真的按时触发雷达 | 4.5 | ✅ 本机验过：六个 `NextRunTime` 都武装，雷达 `LastTaskResult=0` |
| 崩溃后 `RestartOnFailure` 真的重启 | 4.6 | ✅ 本机验过，**结论要改**：干活的是 1 分钟 `TimeTrigger` + `IgnoreNew`，不是 `RestartOnFailure`；实测 11 秒回来 |
| toast 真的弹（含需要注册 AppID 的版本） | 6.1 | ✅ 本机验过：`notify_user()` 返回 `True` |
| 最小环境下 daemon 能解析到对的 `claude` | 4.3 | ✅ 本机验过：doctor 报 `same as your login shell` |
| Web 面板在真浏览器里点得通 | 5.1 / 5.2 / 5.3 | ⚠️ HTTP 200 已验；**完整点击流未验** |
| `os.startfile`（`open_path()`） | — | ⚠️ 未验，v1 不阻塞 |
| `install.ps1` 端到端 | 3.1 | ✅ 本机验过（`1985431` / `3ae5ffc` 是这么挖出来的） |
