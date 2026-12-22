# Bug Stories — 每一次翻车与修复

> 产品上市后讲技术故事用的素材库：哪天遇到什么 bug、症状是什么、根因在哪、怎么修的、
> 教训是什么。按时间倒序排（最新的在最上面）。每一条都来自真实开发过程，不是编的。

---

## 2026-12-22 · skill 回合把模板头 64 字符写进会话标题

- **症状**：跑 `/review README.md` 后，会话列表里出现一个叫
  "You are a strict code reviewer. Review the target path below and…" 的会话。
- **根因**：会话自动标题取"第一条 user 消息的前 64 字符"（`text[:64]`），
  而 skill 回合的 user 消息就是渲染后的模板——标题成了模板原文。
- **修复**：skill 路径传入 `_pending_title`（`/<name> <args>`）覆盖自动标题；
  回归测试用假 worker 断言标题为 `/review README.md`。
- **教训**："取输入前 N 字符当标题"只对人类输入成立。任何合成 prompt
  （skill 模板、compact 摘要）进 user 位之前，都要想标题会变成什么样。

## 2026-12-22 · "空会话不落盘"挡不住已有的 11 个垃圾文件

- **症状**：会话列表前 13 条里 11 条 "New conversation"。懒物化守卫早就加了，
  但守卫只防"新创建"，之前的旧垃圾一直躺在 `~/.sling/sessions/`。
- **根因**：修 bug 只修了"增量"，没清"存量"。
- **修复**：一次性清扫——`messages` 无 user 且 `events` 为空的会话文件直接删；
  本轮清掉 11 个。
- **教训**：数据类 bug 修复要配一条存量清洗（或迁移）脚本，否则用户侧的
  坏数据永远留在那，还会被截图当"没修好"的证据。

## 2026-12-22 · textual 8.x 里 `Message` 的 import 路径变了

- **症状**：TUI 写完内联权限卡后启动即崩：`ImportError: cannot import name 'Message'
  from 'textual.app'`。IDE 和旧教程都写 `from textual.app import Message`。
- **根因**：textual 8.x 把 `Message` 挪到了 `textual.message`，`textual.app` 里不再
  re-export。升级依赖时旧的 import 写法不会报 lint 错，只有运行时才炸。
- **修复**：`from textual.message import Message`。
- **教训**：UI 框架小版本升级也能破坏 import 面。依赖升级后必须跑一遍真实的 app
  启动（headless `run_test` 就够），不能只看静态检查。

## 2026-12-22 · Tab 选中候选后浮窗"复活"

- **症状**：斜杠补全浮窗里按 Tab 选中 `/model`，浮窗消失了一瞬间又弹回来。
- **根因**：选中处理先 `remove()` 浮窗、再回填 `/model `；回填触发了
  `Input.Changed`，而处理 Changed 的 handler 看到值以 `/` 开头且没有空格前的
  拦截逻辑，又把浮窗挂了回来。事件时序是 **Selected 先于 Changed**，直觉里
  "先清理再赋值"是错的。
- **修复**：回填时记录 `_selection_fill_guard`（精确值 `/model `），Changed
  handler 看到同值直接跳过；下一次真实按键把 guard 清掉。
- **教训**：GUI 事件流里"赋值也是事件"。凡是程序化 set 值，都要想清楚它触发的
  handler 会不会撤销你刚做的清理。

## 2026-12-22 · 回合跑一半退出，worker 尾部炸出 NoMatches

- **症状**：headless 测试里回合结束前关掉 app，`run_agent` 的 finally 块抛
  `NoMatches: No nodes match '#feed'`，任务异常无人接收。
- **根因**：finally 里无条件 `query_one("#status")`、`append_entry(...)`、
  `query_one("#send")`——app 已经卸载时这些 widget 全没了。
- **修复**：finally 各段加 `is_mounted` 守卫；卸载状态下只保存会话文件就返回。
- **教训**：清理代码比主逻辑更容易碰上"宿主已死"。测试要覆盖"中途退出"，
  不能只测幸福路径。

## 2026-12-22 · (待定论) 长回合里 API 调用偶发 25–340s 巨慢

- **症状**：真实 key 的 `/review` 长回合（18 轮）总耗时 1323s。打时间戳探针显示
  工具执行全部 <0.6s，慢全在 `api_call` 本身：同一次回合内从 1–9s 逐渐涨到
  24s → 54s → 62s → **91s → 306s → 285s → 341s**。拒绝工具、重试逻辑都不是原因。
- **排查**：
  - 最小复现（拒绝一次 read + 续答）不卡 → 不是拒绝路径；
  - `retry_call` 只捕网络异常，且重试会打日志 → 没有日志说明没重试；
  - 82k token 大上下文裸调用：4–10s；带 tool 历史：3–12s；
  - 上下文 grows 探针：43k token 时 19.5s，71k 时 9.7s——**sling 侧无法稳定复现**。
- **当前判断**：慢在端点（AMD Radeon `developer.amd.com.cn`）服务端，排队/限流
  随时段波动，客户端代码（包括 retry）无嫌疑。18 轮里 ctx 只涨到 43k（compact
  limit 64k），也排除了"上下文过大"这个第一直觉。
- **下一步**：如果换端点（如官方 DeepSeek）仍慢，再回头查
  `_request_agent` 的流式消费是否在某类 chunk 上停等。端点侧问题对 sling 是
  好事（代码没病），但产品上要考虑：状态栏已显示耗时，或许该加"同一回合内
  单次调用超过 60s 给个提示"。
- **教训**：性能归因要先把"每一跳"打上时间戳（工具、API、重试），这次探针
  5 分钟就洗清了工具层和重试层的嫌疑；剩下的只有端点本身。

## 2026-12-21 · bench/unattended 模式被权限层误伤

- **症状**：加上四层静态权限评估后，跑分脚本（bench）和非交互模式（unattended）
  全部挂在权限确认上——没人能按 y。
- **根因**：`execute_tool` 无条件走静态评估，忘了 bench profile 的
  `permission_mode='unattended'` 本来就是"免确认"的契约。
- **修复**：`execute_tool` 入口先查 `permission_mode`，unattended 直接放行。
- **教训**：给默认路径加守卫时，先把所有"旁路契约"列出来逐个核对，否则 CI
  挂了才知道谁被误伤。

## 2026-12-21 · TUI worker 子进程拿不到凭证

- **症状**：只用 `sling login`（没有 shell env、没有 .env）的用户，TUI 发第一条
  消息 worker 直接崩。
- **根因**：worker 是 `python -m sling.tui --worker` 起的新进程，`import config`
  时就 demands API key，此时没人给它 `apply_credentials()`。
- **修复**：worker 入口在 import config 前先 `apply_credentials()`。
- **教训**：模块 import 时读环境/做 IO 是定时炸弹（见下一条）。所有子进程
  入口都要重走一遍主入口的凭证装配链。

## 2026-12-21 · `Config` import 时即崩，login 命令反而不 能用

- **症状**：新用户想 `sling login` 存 key，但 login 命令本身 import 了 config，
  config 又因为"没有 key"直接 raise——先有鸡还是先有蛋。
- **根因**：`config.py` 在模块级 `raise RuntimeError` 校验 key，把"配置未就绪"
  和"代码坏了"两种情况混成了一种。
- **修复**：login/logout/status 延迟 import config；config 的校验挪到真正发请求
  的路径上。
- **教训**：CLI 工具里"配置管理"命令必须能在零配置状态下运行。import 副作用
  只允许"读"，不允许"校验失败即崩"。

## 2026-12-21 · `.env` 里有真实 key，测试却全绿

- **症状**：凭证优先级重构后测试全过，真实用户却报告 key 被忽略。
- **根因**：测试环境 `.env` 恰好有真实 key，`load_dotenv(usecwd=True)` 在 import
  时就把它灌进了 env，测试 mock 的层级顺序根本没被触发。绿灯是假象。
- **修复**：凭证 fixture 先 import config、再 pop 环境变量、再 `monkeypatch.chdir(tmp)`
  隔离；优先级测试改为显式构造每一层。
- **教训**：涉及"环境变量优先级"的代码，测试必须显式清洗环境，否则你测的是
  自己机器的状态，不是代码的行为。

## 2026-12-21 · `api_key` 优先级顺序写反

- **症状**：login 存的 key 永远被 .env 里的旧 key 盖住。
- **根因**：`or` 链的顺序写反了——正确语义是"真实 env > credentials > .env"，
  写成了 ".env > credentials"。
- **修复**：调换求值顺序，并加了一条"四源各配一个假 key，断言取到的是最高层"
  的测试。
- **教训**：`a or b or c` 的优先级测试要覆盖每一层，只测"能取到 key"等于没测。

## 2026-12-21 · `Config.work_space` 在 import 时被冻结

- **症状**：先 import 再改 `SLING_WORK_SPACE` 的测试全部用错目录。
- **根因**：`work_space` 字段用了 `default=`（import 时求值），而不是
  `default_factory=...`（实例化时求值）。
- **修复**：改成 `field(default_factory=lambda: Path(os.environ.get('SLING_WORK_SPACE', Path.cwd())))`。
- **教训**：dataclass 默认值里凡是引用环境/时钟/文件系统的，一律
  `default_factory`。

## 2026-12-20 · pytest 捕获 stdin 导致 REPL 测试卡死

- **症状**：跑 REPL 相关测试，整个 pytest 会话挂死不动，Ctrl+C 也进不来。
- **根因**：agent 的输入循环在 pytest 捕获的假 stdin 上等输入，永远等不到；
  又没有 isatty 守卫。
- **修复**：输入循环加 `sys.stdin.isatty()` 检查，非 TTY 直接进入非交互路径；
  测试一律用 `monkeypatch` 注入假输入而不是真等。
- **教训**：任何读 stdin 的循环，第一行就该是 isatty 守卫。CI 环境 stdin 不是
  你想象的样子。

## 2026-12-20 · `/model` 假切换：loop 捕获了旧 cfg

- **症状**：`/model` 显示切换成功，下一条消息还是旧模型在答。
- **根因**：切换函数只 rebind 了模块级 `CONFIG`，REPL 主循环捕获的是启动时的
  cfg 局部变量。
- **修复**：切换函数返回新 cfg，loop 用 `_pending_cfg` 采纳（测试
  `test_model_switch_updates_loop_cfg` 专门盯这个）。
- **教训**：全局配置切换要回答"谁还持有旧引用"。rebind_config 遍历
  `sys.modules` 替换就是这个教训的产物。

## 2026-12-20 · `/model` 接受垃圾模型名，静默成功

- **症状**：`/model garbage-xyz` 也显示"切换成功"，之后每条消息 404。
- **根因**：切换只改了配置，从不向端点验证名字存在。
- **修复**：切换前先 `client.models.list()` 验证；端点不可达时退回宽容行为，
  避免没网时把会话锁死（测试 `test_model_rejects_unknown_name_before_switching`）。
- **教训**："本地合法"和"端点接受"是两回事。写操作型命令要么验证，要么明说
  "下一轮才生效，可能失败"。

## 2026-12-20 · `/new` 物化空会话文件

- **症状**：`/new` 之后放弃对话，`~/.sling/sessions/` 里多出一堆 "New
  conversation" 垃圾文件。
- **根因**：`_save_memory` 无条件落盘。
- **修复**：没有 user 消息就不落盘（`_save_memory` 开头的 any() 检查）。
- **教训**："惰性物化"适用于一切用户可丢弃的资源：没内容就别创建。

## 2026-12-20 · 空回车发给模型，404 墙

- **症状**：REPL 里直接按回车，端点回一堵验证错误墙。
- **根因**：空字符串 user message 原样进了 messages 数组。
- **修复**：主循环跳过空白输入（测试 `test_empty_input_is_skipped_locally`）。
- **教训**：输入边界先于业务逻辑。trim + 空判断应该发生在"进入对话历史"之前。

## 2026-12-20 · 模型选择器里输 `/help` 被当模型名

- **症状**：在 pick_model 的输入提示里输 `/help`，报"没有这个模型"。
- **根因**：选择器把任何输入都当编号或名字解析。
- **修复**：`/` 开头的输入直接取消选择器并回显提示（测试
  `test_picker_cancels_on_slash_input`）。
- **教训**：嵌套交互模式里要考虑"用户的肌肉记忆是斜杠命令"。

## 2026-12-19 · tui.py 移包后 CI 的 E902

- **症状**：本地 `python tui.py` 好好的，CI 上 ruff 报 `E902`（文件不存在）。
- **根因**：CI 脚本写死了 `ruff check src tui.py`，而 tui.py 已挪进
  `src/sling/`。
- **修复**：CI 改为 `ruff check src`。
- **教训**：CI 命令里的路径是隐性契约，挪文件时全局搜一遍 CI 配置。

## 2026-12-19 · 版本号忘升，uv.lock 过期

- **症状**：加了依赖后 push，CI 的 `uv sync --locked` 报 lock 文件不同步。
- **根因**：改了 pyproject 忘了重锁；顺手发现版本号也忘了升。
- **修复**：把 `uv sync --locked` + `uv lock --check` 纳入 push 前本地清单。
- **教训**：push 前本地先跑 CI 同款命令（ruff + pytest + uv sync --locked），
  这条已写进个人清单，每次提交前执行。

## 2026-12-19 · PowerShell 中文 mojibake 冤案

- **症状**：PowerShell 控制台打印 KamaClaude 源码注释全是乱码，一度怀疑文件坏了。
- **根因**：控制台代码页不是 UTF-8；文件本身是正常的 UTF-8。
- **修复**：验证用 Python `ascii()` 转义打印，或 `chcp 65001` 后再看。
- **教训**：显示层乱码 ≠ 数据损坏。先验证字节，再怀疑文件。
