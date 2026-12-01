# PA-003 实施决策日志

## 2026-11-27 — PA-006 Windows executable packaging

- A reproducible Windows onedir build uses isolated Python 3.11, pinned PyInstaller 6.22.3, the desktop `PoJiaAI.exe`, and a separately bundled `PoJiaAI-Worker/PoJiaAI-Worker.exe`. Frozen desktop code launches the sibling Worker EXE rather than recursively invoking itself as Python.
- The desktop EXE archive was inspected for `app.main`, `runtime`, `computer_agent`, `pywinauto`, and `comtypes`; the Worker EXE `--help` smoke exits 0. PowerShell build and shortcut installer scripts parse without errors.
- Model weights, mmproj, and llama.cpp runtime remain external under `D:\PoJiaAI`. Both EXEs were built and hashed locally, then excluded from Git. Opening the packaged desktop UI and end-to-end desktop acceptance remain pending until the user hands back the active window.

## 2026-11-27 — PA-006 bounded computer-agent sequences

- The desktop Agent now asks the local model for a sequence of at most eight typed operation requests, constrained by the task's remaining step budget. The entire request list is schema/permission checked and frozen before preview; concrete paths, windows, and current state are revalidated just in time before each step so a later edit/read can legitimately depend on an earlier successful write.
- The full request sequence is previewed, but execution advances only after one explicit user click per step. Each mutating operation gets its own short-lived approval bound to the concrete plan; executor scope and paths are revalidated immediately before effect. A failed, paused, revoked, or stopped task clears all remaining plans. The sequence is not persisted as executable approvals; after pause/restart, the user must replan remaining work.
- Backend regression exercises two approved workspace writes, a subsequent readback, step-budget rejection, and all-or-nothing validation failure. GUI interaction and cross-restart sequence continuation remain unverified pending safe desktop handoff.
- Visual task rows now have an explicit recovery action for interrupted/faulted tasks. Requeue preserves the success cursor and current in-progress image; a fault-isolated Worker is allowed to confirm the inference slot idle and exit before the desktop starts its replacement process.
- The production vision pipeline now reads `/props` before and after inference, rejects unknown GGUF identity and rejects a model change during recognition. Identity lookup counts toward the same 20-second end-to-end budget. Unit tests cover unknown identity before request and identity change after response; live verification of this added guard is pending.

## 2026-11-27 — PA-006 visual cursor and cancellation isolation

- Every visual task now stores `success_checkpoint` independently from `current_image`; the compatibility `checkpoint` column mirrors only the last transactionally committed item. Older unfinished tasks replay from the beginning rather than risk skipping an image.
- Image annotation, per-task unique-sample accounting, and successful cursor advancement commit in one SQLite transaction. An imported image with no committed annotation remains resumable at `current_image`.
- Visual model execution uses a daemon worker thread with a bounded cancel grace. If inference does not stop, the worker moves the task to `faulted`, stops scheduling, and intentionally retains the process-shared inference lease. It does not release the GPU slot to another local agent based on an unconfirmed cancellation.
- Stream completion requires both SSE `[DONE]` and `finish_reason=stop`; OCR, model inference, JSON Schema validation, and model identity lookup share a 20 second budget. Slot-drain checks are bounded and fail closed.
- Actual IQ2_M visual recognition and isolated-store tests pass after this change. CUDA/Vulkan matrix and final desktop workflow remain pending; no GPU profile change is claimed from source inspection alone.

## 2026-11-27 — PA-005 local inference ownership and recovery

- A single cross-process file lease serializes chat, visual analysis, and the independent visual worker against the shared llama.cpp slot.
- The deployed b12774 build returns HTTP 501 for `POST /slots/0?action=cancel`; cancellable chat therefore uses the streaming endpoint and closes its owned HTTP response. The lease is released only after `/slots` reports idle. On delayed cancellation, a background waiter retains the lease rather than allowing overlapping GPU work.
- The same owned-stream cancellation and slot-idle wait applies to vision requests and Agent planning. The visual scheduler persists pause/resume/stop state around active-request cancellation; it never posts to the unsupported slot-cancel route.
- The desktop checks the selected model identity and context against `/props`. A foreign, externally owned service is reported as a mismatch and is never stopped or adopted automatically.
- Behavior settings support version comparison and rollback to a selected prior snapshot. Computer Agent events are recorded in a local append-only hash chain; an invalid chain fails closed before further logged actions.
- Tool permissions live in a separate local allowlist enforced by `ComputerAgent.plan`; new installations default to read-only actions, while every mutating action continues to require a fresh plan-bound user approval.
- Live IQ2_M acceptance remains blocked by an already-running externally owned IQ3_S server on the shared single slot. No driver change, model replacement, or forced process termination is permitted for this validation.

## 2026-11-27 — Stage 0 baseline

- **证据：**RTX 3060 12 GiB、NVIDIA 512.15；可用 RAM 8.68 GiB（低于 16 GiB 提示线）；Vulkan llama.cpp b12774；唯一服务当前为 12 GPU 层 / 2048 context / 6 线程；GPU 可用 3264 MiB。
- **决策：**依任务书继续 stage 1，但保留桌面会话，不自动关闭任何应用；只运行一个 llama-server。开始每个模型候选前记录资源，若系统可用 RAM <3 GiB、GPU OOM 或启动失败，则停止并回退。
- **理由：**任务书明确允许低于 16 GiB 时继续 stage 1；当前桌面应用属于用户会话，不能擅自终止。模型服务的单实例约束可避免叠加显存与内存负载。
- **回滚：**PA-002 已知可运行参数为 Vulkan `-ngl 12 -c 2048 -t 6 -tb 6 --reasoning-budget 64`。出现资源门槛时停止候选，按此参数恢复 IQ3_S；不变更系统驱动。
- **原始证据：**仅本机 `D:\PoJiaAI\logs\pa003\baseline-20261127-101812.txt` 与 `server-help-20261127-101812.txt`。

## 2026-11-27 — Stage 1 IQ3_S memory shaping

- **参数核对：**build 12774 `--help` 确认 `--n-gpu-layers`、`--n-cpu-moe`、`--mmproj-offload`、`--flash-attn`、K/V cache type、threads-batch、Jinja 和 reasoning-budget 参数存在。`--mmproj-use-gpu` 不存在；阶段 2 使用官方 `--mmproj-offload`。
- **实测：**`-ngl 99 --n-cpu-moe 8` 与 16 显存约 11.9 GiB、空闲不足 220 MiB；不做推理并停止。`--n-cpu-moe 24` 显存 9218 MiB，不到下限。23 层空闲为 9629 MiB，短答后 9666 MiB，RAM 最低观测 8.90 GiB，中文短答通过，生成速度 4.84 tok/s。
- **决策：**在阶段 1 暂以 CPU MoE 23 作为可运行目标显存配置，进入阶段 2；它明确未达到 8 tok/s，阶段 7 IQ2_M 路径必须保留。首次 8 层因显存超上限，反向增加 CPU MoE 层数重测；理由是 GPU 只剩约 210 MiB，不安全且违反资源目标。`--fit` 对用户设置 `-ngl 99` 报告无法自动拟合，不依赖自动回调。
- **回滚：**阶段 2 若失败，停掉候选服务并回到 PA-002 `-ngl 12 -c 2048 -t 6 -tb 6 --reasoning-budget 64`；保留 Vulkan build、IQ3_S 和驱动。
- **原始证据：**`D:\PoJiaAI\logs\pa003\stage1-ncmoe{8,16,23,24}*.log` 及 err 日志；仅本机保存。

## 2026-11-27 — Stage 2 engine parameters

- **实测参数：**`-ngl 99 --n-cpu-moe 23 --mmproj-offload -fa on --cache-type-k q8_0 --cache-type-v q8_0 -c 4096 -t 6 -tb 6 -np 1 --jinja --reasoning-budget 64`。模型服务启动正常，视觉投影上下文有 Vulkan compute buffer；KV buffer 合计 304 MiB。
- **结果：**短中文回答 4.77 tok/s，低于目标；JSON 超过30秒，图片超过20秒，两者均取消并记录失败。配置没有达到目标，不能用 4K/Q8 作为阶段验收完成理由。
- **决策：**保留该失败配置作为阶段 3 引擎比较基线；驱动/引擎切换需基于官方最低驱动要求、离线回滚材料和 PA-002 Vulkan 启动配置，升级不成功可恢复 Vulkan。
- **回滚：**保持 IQ3_S、本机 b12774 Vulkan；可回到 PA-002 12/2048/6，或阶段1目标显存参数 99/23/2048/6。
- **原始证据：**仅本机 `D:\PoJiaAI\logs\pa003\stage2-iq3s-ncmoe23-ctx4096-q8-fa.*.log`。

## 2026-11-27 — Stage 3 driver / CUDA evaluation (incomplete)

- **硬件兼容核验：**本机 Windows 10 Pro 22H2 (19045)、RTX 3060、驱动 512.15。llama.cpp b12774 提供 CUDA 12.4 Windows x64 运行时包；NVIDIA 官方 610.88 页面列出 Win10 64-bit 与 RTX 3060。CUDA 12.4 GA toolkit 对应 Windows driver 551.61；现有 512.15 不满足该 GA 要求。
- **回滚证据：**旧显示驱动 INF `oem24.inf` 已通过 `pnputil /export-driver` 导出至本机 `D:\PoJiaAI\drivers\pa003`（1,580,357,513 bytes）；INF 签名状态 Valid。Vulkan b12774 runtime 53 个文件复制至 `D:\PoJiaAI\runtime-vulkan-b12774-backup`，逐文件 SHA256 manifest 匹配；服务 EXE 与 `ggml-vulkan.dll` 哈希已保存在本机终端输出。
- **安装状态：**NVIDIA 610.88 官方安装包 979,651,304 bytes，SHA256 `576A90C6F6EEA47748DB1DEFCBCA1746C81FE4EB972F3132D30878778CEE0B09`，Authenticode Valid，Signer NVIDIA Corporation。启动 `-s -noreboot -noeula` 后仍弹出“NVIDIA 安装程序”界面且驱动仍报 512.15；需人工交互。未安装 CUDA build、未声称驱动升级成功，不重启。
- **安全决策：**不在此安装阶段的界面上进行自动确认、不触发重启。保留官方签名安装包、DriverStore 导出包和 b12774 Vulkan 备份；后续在人工完成安装并确认 `nvidia-smi` 版本变化后，再安装/验证 CUDA b12774。
- **后续风险：**启动使用 Vulkan 备份的单实例加载在当前后台状态下未完成模型初始化（10GiB working set、GPU 约1GiB、health 503）；已停止仅由本轮启动的 PID 24740。原 PA-002 和其它用户应用未停止。
- **原始证据：**本机 `D:\PoJiaAI\drivers\pa003`、`D:\PoJiaAI\runtime-vulkan-b12774-backup`、`D:\PoJiaAI\logs\pa003\stage4-vulkan-rsn.*.log`。

## 2026-11-27 — Stage 4/5 probe preparation (not accepted)

- **决策：**独立探针新增 `--probe` 选项，支持单独运行 text / reasoning / json / vision，并可传入 768px 图片；不得改 `app/` 业务代码。对照任务书 reasoning 参数顺序，并记录完整 backend content 与 `\n\n` 分隔符，而非仅隐藏或截断字符串。
- **验证：**`python -m py_compile tests/run_pa003_probes.py`、`--help` 和 `git diff --check` 成功；这些属于脚本检查，不是模型验收。由于驱动安装器要求人工交互、模型备用启动未就绪，Stage 4/5 的 PA-003 推理尚未重新实测，视觉/Reasoning 仍为待运行。
- **回滚：**探针更改独立于 `app/`；启动失败时停止唯一 PA-003 进程，保留 PA-002 运行时及原有应用。

## 2026-11-27 — Driver update and safe inference follow-up

- **新状态证据：**随后本机 NVIDIA 安装完成；`nvidia-smi` 显示 610.88，设备 INF `oem30.inf`、DriverVersion `32.0.16.1088`，系统无需手动重启即可识别更新。未确认旧 512.15 是否仍可通过 Device Manager 回滚；原导出的 INF 与 Vulkan 备份仍在。
- **运行时资产：**b12774 release 链接的 CUDA 12.4 x64 ZIP HEAD 返回 200，长度 391,443,627；本地完整下载 SHA256 `8C79A9B226DE4B3CACFD1F83D24F962D0773BE79F1E7B75C6AF4DED7E32AE1D6`，ZIP 可列出 `cublas64_12.dll`、`cublasLt64_12.dll`、`cudart64_12.dll`。GitHub API 限流，尚无独立资产 SHA256 与上游对照；不能据本地哈希声称来源端校验完成。提取试验受后台负载影响中止，未保留不完整目录或改写生产 runtime。
- **Reasoning 实测：**原桌面启动的 PA-002 Vulkan 服务仍为 PID 15928/父进程 `launch.pyw`，未停止。直接流式请求传入 `chat_template_kwargs.reasoning_effort=none`，64-token 上限在 25.76s 完成但结束原因 `length`；仅收到 reasoning_content、final content 为空，reasoning 约 2.61 tok/s，判失败/截断。不是最终答案，不计通过。
- **资源/安全决策：**该用户窗口服务仍占 GPU 约8.4GiB、进程工作集约12GiB；不停止用户拥有的服务，也不并行装载测试模型。一个额外的由本轮启动的 b12774 Vulkan 加载实例曾停留在 health 503，随后仅停止该实例。Reasoning 对比、JSON/图像768px、CUDA 对比及完整阶段6–8矩阵仍未完成。
- **回滚：**生产服务未替换，生产 runtime 未动；CUDA 文件不部署。保留 `D:\PoJiaAI\runtime-vulkan-b12774-backup` 与旧 INF 导出。选择性验证需由用户先关闭桌面“破甲 AI”窗口，或另安排低负载维护时段；不得擅杀其进程。

## 2026-11-27 — Editable behavior safety policy

- **决策：**把角色/行为设置中的安全边界改为可编辑的版本化配置，注入聊天、代码工作台、桌面视觉识别、独立视觉 Worker 和计算机 Agent 的模型请求；配置变化保存即在下一请求生效，并支持差异查看及回滚。
- **边界：**可编辑内容只作为模型行为策略，不授权新增工具。计算机 Agent 的工具 schema、工作目录及窗口/进程范围、独立工具权限、逐项审批、急停和执行前校验继续由执行器单独强制。验证码/登录挑战及账号交易交人工处理仍是固定策略。此固定提示不声称执行器对页面语义做了额外硬拦截。
- **验证：**`python -m unittest discover -s tests -v` 通过 69 项；`python -m compileall -q app tests` 及 `git diff --check` 通过。覆盖可编辑策略的保存、版本差异、指定回滚、长度校验和 Agent 固定边界。
- **未验证：**桌面界面中的实际编辑/应用/回滚操作与模型端策略效果，等待用户稍后交还当前桌面会话；未启动或停止模型服务。

## 2026-11-30 — PA-006-REV03 delivery hardening

- **基线：**开发分支从远端 `5e2d8b5` 继续；上一阶段策略变更已通过 GitHub API 发布到该分支。机器为 RTX 3060、Studio 621.40；现有 IQ2_M CUDA 4096 服务健康，空闲 GPU 10,614 MiB，超过 10,500 MiB 上限。桌面有两个旧版本窗口，快捷方式指向 Python 3.15 的源码启动器；数据目录有 4 条持久化草稿、8 个会话、20 条消息，视觉任务为空。保留所有草稿与数据。
- **决策：**正式 EXE 在版本化发布目录安装；改桌面入口前备份旧 `.lnk`，附回滚脚本；移除构建时无条件更新 pip，使用隔离环境中固定依赖。模型状态页新增真实 props 与监听进程信息校验，避免只展示所选配置冒充实际后端。受保护审计日志可查看并安全复制导出，但不能覆盖源文件。
- **视觉观测：**给识别成功路径添加图片读/编码、OCR、模型身份检查、请求/槽位排空、Schema 校验、数据库事务和推理队列等待阶段计时；日志仅记录 run/task ID、样本 SHA256 与耗时，不记录图片路径、OCR 或页面内容。
- **资源决策：**WDDM 最新观测 10,614 MiB 超限。此前归因中 NVIDIA Overlay 占显存较多；本轮不关闭用户其他软件或改系统设置。模型卸载比例测试需在当前 app 的“停止并释放资源”正常停止后进行，参数范围优先尝试 99/97/95，保持 4096 context、4线程及当前 Q8 KV；每次仅单服务。
- **未决真机验收：**行为配置在实际模型回答中的变化、20轮/2000字、取消/恢复、隔离 Notepad Agent、权限撤销/急停、真实普通软件页面视觉准确性与入库、8组后端/量化性能矩阵和正式 EXE 双击重启，均须逐项记录。没有用户授权普通业务页面图像时只用既有脱敏/合成样本并明确限制。

## 2026-11-30 — PA-008 chat-driven local Agent

- The chat Agent uses strict JSON decisions and the existing `ComputerAgent` executor. Each mutating operation remains a separate immutable approval; enabled tool IDs are enforced by the executor, independent of editable behavior prompts.
- Repeated identical tool/action arguments are suppressed before executor dispatch. The real local model repeated `read_text` after successful reads, so the desktop run is recorded as incomplete rather than synthesized as success. The guard preserves a resumable draft and prevents an identical retry from producing another side effect.
- A packaged EXE must not treat itself as a Python interpreter. Approved Python tasks use a verified Python 3.11 launcher/interpreter or fail closed.
- The fixed-runner and approval flow is not an OS sandbox. An approved Python/Node/PowerShell program may still have the user's OS-level filesystem/network access. Do not describe workspace scoping or a child process as a security boundary; stronger Windows restricted-token/AppContainer isolation remains unverified.
- Follow-up: the model produced an empty `run_task.target` twice despite an exact filename instruction. The structured JSON schema now requires a non-empty bounded target, the local-agent prompt states runner/target rules, and the fixed Python unittest runner accepts an exact authorized `test*.py` file as well as the existing directory mode. The executor validates the file and binds its hash into the approval scope; it still rejects empty targets and non-test Python files.
- Unique real desktop follow-up: `PA008-20261201T003919Z-RPT2`. With the rebuilt EXE, the actual chat Agent authored `calculator.py` and `test_calculator.py` in a fresh authorized local directory, then proposed `python_unittest` with exact target `test_calculator.py`. After approving that immutable operation in the UI, the app showed `exit_code=0`, `Ran 5 tests ... OK`. The model repeated the identical test call; the repeat guard blocked its second execution and the final response used only the first real result. File hashes and artifact identity are in the RPT2 report.
- RPT2 automation: 89 tests passed; compileall, diff-check, and new exact-file/empty-target tests passed; desktop and independent Worker onedir builds succeeded. RTX 3060 VRAM remains outside the prior limit in the latest sample (10,764 MiB). The WindowsApps `py.exe` launcher surfaced a brief console window during the approved test; it closed and returned a successful result. Avoid claiming a polished background test experience until this launcher behavior is fixed or verified.
- Remaining PA-008 acceptance is incomplete: the calculator GUI was authored but not launched; no Notepad UIA, repair/project, organizer/package, offline task, revoke/emergency-stop suite, visual page, 20-turn/long-text, or restart/close-resume acceptance. Script execution is not an OS sandbox. See `docs/acceptance/PA008-20261201T003919Z-RPT2.md` and prior report `docs/acceptance/PA008-20261130T153845Z-RPT1.md`.

## 2026-12-01 — PA-009 Windows UI Agent hardening

- **Failure found in actual chat trace:** the local model invented `window_id=1` without first calling `list_windows`; the old executor attempted UIA attachment and failed. The desktop CUA transport later became unavailable, so the repaired flow has not yet been re-run through the PoJiaAI chat and is not accepted as a business success.
- **Decision:** introduce per-task observed-window binding. A window handle is usable only if it was returned by the current task's `list_windows` call, and the cached identity includes PID, executable path and process creation time. Begin, pause, resume, stop, permission revocation and app whitelist changes clear the observed set. This rejects guessed/stale handles before UIA operations.
- **Tools:** expose screenshot/OCR observation, bounded client-area coordinate clicks and a fixed key whitelist to the model. These remain independently permission-gated and every mutating action requires a one-time approval. The screenshot tool delegates to the currently loaded vision pipeline and enforces a 20 second budget.
- **Packaging:** rebuilt the versioned desktop EXE and updated the desktop shortcut without overwriting earlier releases or user data. Current binary identity and local path are recorded in the unique PA-009 report.
- **Verification limits:** 34 focused computer-agent/local-agent tests pass; the full suite also passes (92 tests); `compileall` and diff checks pass. Actual Notepad save, calculator GUI, autonomous bug repair, offline operation, revoke/emergency-stop desktop flow and full business acceptance remain pending. See `docs/acceptance/PA009-20261201T-RPT1.md`.
- **Security boundary:** this change binds UI actions to an enumerated allowlisted process identity but does not claim an OS sandbox for approved script execution; child-process isolation still needs a Windows restricted-token/AppContainer design and adversarial verification.

## 2026-12-01 — PA-009-R1 transport and runtime diagnosis

- **Transport separation:** `Transport closed` was emitted by Codex-side desktop automation endpoints (CUA and later computer-use Node REPL). It is not an error from PoJiaAI or its UIA executor. A short interval of Node REPL control was usable and exposed the PoJiaAI window. The transport later failed again, including reset, preventing more chat submission. Do not classify this as a PoJiaAI internal agent crash.
- **Actual internal Agent result:** PoJiaAI chat emitted a real `launch_app` decision; its executor correctly rejected the request because the selected task's `apps` allowlist was empty. The workspace picker creates a new `ComputerAgent`, so application grants are session-scoped and must be granted again after workspace changes. A real UI confirmation then added Notepad to the current task, but the external control channel failed before another chat operation. This was a test setup/grant lifecycle gap, not an excuse to bypass executor checks.
- **Runtime ownership:** the healthy CUDA IQ2_M server PID 2568 was a child-owned process of legacy Python workbench PID 9156 and served 127.0.0.1:59871. The versioned EXE reused it. No server or unrelated process was stopped. Cold-start ownership and shutdown of the new EXE are still unverified; do not start a second heavyweight model while that endpoint remains owned by the legacy app.
- **Checkpoint fix:** completed/idle checkpoints represent terminal history, not resumable work. The picker may begin a new task while preserving the old checkpoint until the next atomic save. Stopped and unknown checkpoint states continue to fail closed.
- **Acceptance:** see `docs/acceptance/PA009-R1-20261201T-RPT1.md`. Full 94-test and focused 26-test suites pass; this does not substitute for Notepad/calculator/repair chat acceptance.

## 2026-12-01 — PA-010 STD V1.1 evidence registry

- **Scope:** establish all 17 test recipes and the shared failure registry before broad product changes. Catalog rows include preconditions, procedure, machine assertions and a binary human judgment. Issue #4's actual Notepad, calculator and model-led repair tasks map into the existing Windows/programming/runtime/permission/evidence modules.
- **Storage:** versioned SQLite migration `app/migrations/001_acceptance_registry.sql`; registry API and code dictionary in `app/acceptance_registry.py`; reproducible CLI in `tests/pa010_acceptance_registry.py`. Each result records evidence layer, simulated marker, commit, EXE hash, times, redacted stdout/stderr, exit code and artifact hash. Failure events append only, including recurrence; retest success does not erase history. Do not store raw private output in this DB.
- **Truth model:** `PASS`, `FAIL`, `BLOCKED`, `NOT_RUN`, `UNVERIFIED`; only PASS is a pass. A coded BLOCKED/FAIL/UNVERIFIED creates a new event. Catalog/registry tests verify the framework only; they do not certify the product modules or the four-layer acceptance.
- **Transport:** when the Codex desktop channel returns `Transport closed`, classify it as a desktop-control blocker unless PoJiaAI internal health logs establish a separate internal fault. Keep app API/integration results distinct from formal EXE and real desktop results.
- **Dependency gating:** add an explicit per-module CLI/API, EXE and human-desktop dependency matrix before selecting tests. Do not stop the legacy Python workbench/model service to create an unowned test slot; mark its cold-start and model-swap cases blocked/not-run until authorized maintenance or an isolated machine is available.
- **Harness invocation:** a direct `python -m unittest tests.test_vision_*` invocation failed imports because those modules expect the `tests` discovery path. Preserve it as `PA-17-TEST_HARNESS_ERROR`; rerun using the repository's documented discovery command and keep both event and rerun result.
- **RPT2 independent execution:** ran bounded executor checks, one active IQ2_M CUDA live API profile, synthetic-vision inference, two-minute service health sampling, and full source discovery. These are only L1/L2 evidence. Formal 17-item aggregate remains 0 PASS, 1 BLOCKED, 16 NOT_RUN; the live truncation failures and aggregate GPU attribution blocker are retained in local append-only registry run `PA010-20261201T021856Z-4043111cd3`.
- **Desktop transport correlation:** Node desktop app/window enumeration later responded, so the previous `Transport closed` is intermittent rather than a current persistent outage. A selected PoJiaAI HWND/PID mapping did not match its captured screenshot contents (the image showed another app); no UI inputs were sent. Record as `PA-17-EVIDENCE_INVALID`, not an internal Agent failure. Registry run `PA010-20261201T022041Z-f32cd407de`; see `docs/reports/PA010-20261201T0220Z-RPT3.md`.
- **PA03 steady-state follow-up:** 30-minute, 60-second interval loopback sampling finished with 30/30 successful probes, expected IQ2_M identity and owner PID stable, zero health failures. No exit was injected because the server is legacy-workbench-owned. This is only the L2 heartbeat subtest; external Codex transport is not measured by the local probe and no desktop action was attempted after the HWND/screenshot mismatch. See `docs/reports/PA010-20261201T0252Z-RPT4.md`; local monitor JSON SHA-256 `91fe1e4e9a789e25b130dead8330497e87aa53710c5fe5d08a9f76a363e50057`.

## 2026-12-01 — PA-010-R2 review response and candidate-bound gate

- **Review 7299703702 / finding 1 — ACCEPT:** prior gate read each module's latest final-layer result and could mix source revisions; it also included `all_17_gate_pass` inside PA17, which is circular. Migration 003 adds a reviewer-comment reference. Release evaluation now requires explicit candidate commit and EXE hash, then demands L1, L2, and required final layer on that exact source commit; all L3/L4 results must bind one identical EXE SHA. PA17 no longer asserts gate outcome or P0 clearance.
- **Finding 2 — ACCEPT with fail-closed external review:** a structural PE signature, JSON reviewer name, and caller's `PASS` string do not prove execution or independent review. Production L3/L4 recording now verifies an exact, public GitHub Issue #5 attestation authored by the configured reviewer account, binding run/test/layer/commit/EXE/evidence hashes and observed execution; L4 additionally asserts desktop interaction. Database tests run only in an explicit test mode whose release gate is permanently false. The current EXE's Authenticode status is unsigned; this work does not claim OS code-signing. Until a trusted reviewer posts a matching attestation, production L3/L4 PASS is unavailable.
- **Finding 3 — ACCEPT:** window diagnostics bind HWND to PID/process creation/path, UIA PID/title, foreground, screenshot source/time/hash, coverage and z-order/occluders. A pure fail-closed predicate has negative tests. Since screenshot pixels are not imported into that script, it reports correlation-only/unverified, always sets `input_allowed=false`, and can never emit a desktop acceptance PASS.
- **Finding 4 — ACCEPT:** active-model prompts and validators are exploratory L2 probes only. The runner marks formal module eligibility false; a clean subset cannot produce PA10 PASS. The required 8×5 matrix, 30 individually scored Chinese responses, long article, and real image gate remain separate acceptance work. Existing 982 MiB long-context guard and truncation failure are retained.
- **Release effect:** no tests are promoted to formal PASS by this design change. The new gate is intended to fail closed; real deployment and human desktop acceptance remain separate work.

## 2026-12-01 — PA-010-R2 evidence integrity and desktop correlation

- **Evidence trust:** a reported PASS is accepted only when an exclusive, unique evidence artifact matches its run/test/layer/source commit, zero exit code, artifact path/hash, and all applicable assertions. L3/L4 additionally require a valid PE executable with matching SHA, every applicable STD V1.1 assertion, and named human PASS review. Simulated results are never PASS. The independent release gate revalidates the latest formal evidence for all 17 tests and rejects any open P0 blocker.
- **History protection:** migration 002 adds append-only guards for catalog, runs/results, and release blocker records/events; run completion is one-shot. Evidence creation uses exclusive file creation. Existing v1 rows remain preserved, but unverified historical self-asserted PASS rows are not trusted by the new release gate.
- **Performance evidence:** replace repeated arithmetic prompts with a pinned diverse Chinese dataset; use per-response timing from the isolated request and verify active model file hashes, multimodal projector, backend, context, offload, threads, and reasoning settings. Never infer an individual response's speed from shared service counters.
- **Desktop diagnosis:** HWND 73920 maps to the observed PoJiaAI process, but the screenshot crop showed other applications and the foreground window was Edge; multiple overlapping app windows were present. The mismatch caused zero input events. Classify this as an external capture/target-isolation blocker, not an internal PoJiaAI Agent failure. No process was stopped or activated.
- **R2 live boundary:** the actual IQ2_M CUDA profile returned 6/6 attempted varied non-long cases with valid per-request timings; the long-text case was safety-blocked at 982 MiB free VRAM. A separate 64-token diagnostic ended with `finish_reason=length`, retained as `PA-10-OUTPUT_TRUNCATED`. These L2 observations are not a formal PA10 result.
