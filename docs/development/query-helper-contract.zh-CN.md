# QUERY、Helper 与启动阶段接口契约

本文说明 `config-root`、`root-environment` 及其下层请求的真实接口，供桥接层与 Helper 开发者排查 descriptor 混用。文档基于 2026-12-05 的正式 SDK 选源和配套 6.12 native 组件；这些说明不构成功能调用前新增的探针、资格检查或安装要求。

适用源码：SDK 选定源与提交 `ef06b7c383a1cd82aa5670490c85168423bb4ae1` 的相关消费者一致。native 使用 r10c 配套组件；其两个源文件与该提交存在其他改动，本文涉及的 Helper descriptor 构造、Helper metadata 返回和 owner 请求处理函数逐字一致。

## 1. 先分清三个请求视图

| 视图 | 显式路由 | 身份/descriptor 来源 | `result` 的含义 |
|---|---|---|---|
| LegacyKey V2 普通 QUERY | LegacyKey，`command=1,arg0=0,arg1=0` | 该 V2 producer 自有的 immutable metadata，V2/48B | 普通 V2 capabilities；基础位为 `7`，可另含真实 APPEND 位 |
| LegacyKey V2 凭据扩展 QUERY | 同一 LegacyKey，`command=1,arg0=0x30400,arg1=0` | 与普通 QUERY 完全相同的 metadata anchor/length/version | 普通位集合加 provider 实际支持的凭据服务位 |
| Modern EarlyHelper | 明确选择 EarlyHelper，直接 `SESSION_OPEN` | 经实际 Helper 身份认证后写入的 V3/80B metadata | OPEN 的 `result` 是 session；capabilities 在 metadata 中 |

ManagerOwner V3 还有自身的普通和扩展 QUERY 视图。它们的 `owner_state=BOUND`，与 `owner_state=HELPER` 分开。Helper OPEN 不把调用者转换成 Manager；公开 envelope 本身也不授予身份。

此外，`boot_sdk_abi.h` 的 `MSU_BOOT_SDK_QUERY` 是另一套 loader 控制协议。其 `msu_boot_sdk_request.capabilities` 使用 `CHANNEL=1,KERNEL_BASE=2,ENVIRONMENT=4`，合计同样可以为 `7`。该数值不是上述 `MAPLESU_CAP_*` 的替代集合。正式选定源中没有现场自定义日志标签 `sdk_caps`；解释该字段前应先绑定实际打印语句及变量来源。

`0x70426` 是一组合法的 EarlyHelper descriptor 位：

```text
ECHO64     0x00002
READ       0x00004
SESSION    0x00020
CREDENTIAL 0x00400
PROCATTR   0x10000
TASK_STATE 0x20000
APPEND64   0x40000
合计       0x70426
```

该值没有 `QUERY` 位。它不是 V2 普通 QUERY 基础值 `7` 的替换编码。`0x70427` 即使加上 QUERY 位，也不把 V3/80B descriptor 转成 V2/48B descriptor。

## 2. 固定 wire 格式

公共定义见 `runtime/ultra/authorization/request_protocol.h`。selector 为 `flag=52 (0x34),sub=0xa2`；字段为小端固定宽度值，结构体 8 字节对齐。V2 与 V3 请求、响应均为 48B，V3 的身份 metadata 为 80B。

| 偏移 | V2 请求 | V3 请求 |
|---|---|---|
| 0 | `u32 magic` | 同左 |
| 4 | `u16 version=2,u16 length=48` | `u16 version=3,u16 length=48` |
| 8 | `u32 command,u32 reserved=0` | `u32 command,u32 expected_epoch` |
| 16 | `u64 request_id` | 同左 |
| 24 | `u64 response_user` | 同左 |
| 32 | `u64 arg0` | 同左 |
| 40 | `u64 arg1` | 同左 |

响应按偏移依次为：`completion_magic:u32,version:u16,length:u16,command:u32,status:i32,request_id:u64,result:u64,metadata_address:u64,metadata_length:u32,metadata_version:u32`。

请求/响应 magic 分别为 `0x3251534d` / `0x3252534d`。响应必须与当前 request 的 command/request_id/version/length 对应；未收到完成标记与已完成的原生失败是两种状态。

`metadata_length`、`metadata_version` 的含义取决于 command：QUERY 返回 descriptor 大小和版本；多数 management 命令使用 `metadata_length` 承载其 effects，`metadata_version=0`。不要按 QUERY 的解释统一读取所有响应。

## 3. LegacyKey V2 QUERY 与 READ

实际发送器为 `module_base_kernel_request.cpp::exchange_v2`。成功 QUERY 必须带 QUERY 位、有效 metadata anchor，并声明 V2/48B。它没有 `query.result == 7` 的硬编码全等判断。

读取完整 descriptor 的实际消费者是 `kernel_read_legacy.cpp::maplesu_kernel_metadata_v2`。它顺序执行：

1. 用显式 LegacyKey 路由协商普通 QUERY。
2. 用实际 READ 取 anchor 处的完整 48B metadata。
3. 校验 metadata 的 magic、version、length、地址派生及 layout 事实，且 `metadata.capabilities == query.result`。
4. 仅在当前 key、进程、auth state 连续时发布结果；缓存仍绑定这些身份及 anchor。

这里的相等校验保证 producer 返回的 QUERY 与其 descriptor 是同一个视图。直接把普通 QUERY 的结果改成 `7`，却仍返回含 `0x70426` 的 descriptor，会在第三步返回 `ERR_MODULE_INTERNAL_APPEND (-19996)`。将相等改为位包含会掩盖视图混用。

普通 V2 descriptor 为 48B：`magic:u32,version:u16,length:u16,capabilities:u64,kernel_base_displacement:i64,legacy_metadata_displacement:i64,layout_displacement:i64,layout_length:u32,layout_version:u32`。位移始终相对于 native descriptor anchor，而非拷贝后的用户地址。

## 4. 凭据扩展 QUERY

`legacy_hook_private.h` 中的 selector 为：

```cpp
MAPLESU_KEY_CREDENTIAL_QUERY =
    MAPLESU_CAP_CREDENTIAL | MAPLESU_CAP_PROCATTR | MAPLESU_CAP_TASK_STATE;
// 十六进制 0x30400
```

`maplesu_request_credential_channel` 先取普通 QUERY，然后发该扩展 QUERY。producer 保持同一 metadata anchor/48B/version2，仅在扩展响应 `result` 中报告实际 provider 支持的服务位。SDK 要求：

```text
extended.metadata_address == ordinary.metadata_address
extended.metadata_length  == ordinary.metadata_length
extended.metadata_version == ordinary.metadata_version
(extended.result & ~0x30400) == ordinary.result
若返回任一扩展位，则必须包含 CREDENTIAL
```

不带扩展支持的历史 producer 若忽略该 selector 并原样返回普通视图，仍按既有 legacy 路径处理。有 CREDENTIAL 的正式扩展则继续打开真实 Key management session。该扩展没有为普通 descriptor 改名或附加 Helper 身份。

正式 producer 的对应实现是 `maplesu_boot_sdk.c::request_v2_init` 与 `request_v2`：普通 QUERY 来自 `sdk_request_metadata`；只有明确的凭据 selector 才附加 provider 的实际凭据位。

## 5. Modern EarlyHelper OPEN

正式 Helper 在受保护安装与 native 服务流程认证其当前执行实例后，选择 EarlyHelper 路由，并直接调用 `maplesu_request_helper_open`。它不通过 LegacyKey QUERY 获取身份，也不通过改 capabilities 或放开 PID 获得身份。

首次 OPEN：

```text
request.version = 3
request.command = SESSION_OPEN (4)
request.expected_epoch = 0
request.arg0 = 0
request.arg1 = &management64

management.host/session/handle/address/flags/reserved = 0
management.data_user = &metadata80
management.length = 80
```

成功回执的 `result` 为非零 session，`metadata_address` 为 immutable Helper descriptor anchor，`metadata_length=metadata_version=0`。metadata80 含 `owner_schema=1,owner_state=HELPER(2)`、非零 installation epoch、当前 fullUID 和 native host instance；其 common 部分为 V3/80B。

`valid_helper_metadata` 接受真实 Helper 基础位 `ECHO64|READ|SESSION|CREDENTIAL`，以及真实存在的 `PROCATTR/TASK_STATE/APPEND_AUDIT/APPEND64`；它拒绝外来位和错误 descriptor 形状。`0x70426` 是其中一个合法组合，`7` 缺少 Helper session 和凭据服务。

后续请求保留当前 session、host、epoch、fullUID、auth state 及执行实例生命周期。已有 session 用 ECHO 验证连续性。正式 native producer 对已认证 Helper 的 QUERY 返回 `-EPERM`；它不会让 Helper 领取 Manager QUERY descriptor。

Helper 的普通 READ 范围也受其真实协议约束。不要把 Helper 会话等同于 Manager 的通用 ALLOC/WRITE/EXEC 或 UID 发布能力。

### 5.1 80B descriptor 与 88B 记录

V3 descriptor 的完整 80B 布局为：common V2 形状字段占 0—47B，`owner_schema:u32` 在48，`owner_state:u32` 在52，`owner_epoch:u32` 在56，`owner_full_uid:u32` 在60，`host:{low:u64,high:u64}` 在64。common 自身的 version/length 仍声明 V3/80B。

`helper_boot.cpp` 另有文件后缀 `.boot_session.capability` 的 **88B 模块启动记录**：

| 偏移 | 内容 |
|---|---|
| 0—7 | `MSCAP01\n` magic |
| 8—43 | 当前 boot_id，36B |
| 44 | 阶段字符 `C/P/U` |
| 45—47 | 零保留字节 |
| 48、56、64、72 | work receipt 的 dev、inode、ctime秒、ctime纳秒，四个小端u64 |
| 80—87 | 原模块阶段错误，按有符号i64解释 |

这份记录用来绑定同次 boot 与实际 work receipt。它没有 QUERY 位集合，也不是 `maplesu_metadata_owner_v3`；把它作为 metadata80 传给 OPEN/READ 是结构混用。

另一个同为88B的量是 `MAPLESU_APPEND64_BYTES`，表示 append64 数据布局大小。该数据由 descriptor 的位移引用，与80B身份 descriptor、88B模块启动记录分别解释。

## 6. `config-root` 实际做什么

阶段日志来自 `helper/bootstrap_runtime.cpp::initialize_core`：

```cpp
module_root::set_current_root(false);
```

`idx070/module_root.cpp::set_current_root_impl` 先获取实际 credential channel。现代 Helper 使用 OPEN metadata 中的能力，随后发送 `CRED_ROOT (10)` 与 `TASK_STATE (26)`，并分别保存原回执及 effects。所需 `CREDENTIAL|TASK_STATE|PROCATTR` 来自真实服务合同，相关检查已有于该原生调用内部。

该函数还执行当前进程的 session、namespace、cgroup 和 procattr 等步骤，每一步保留其真实 phase/error/errno。因此 `config-root rc=-19999` 并不唯一指向 QUERY；要结合当前 auth mode、实际发出的 command 和 root transition phase 定位。

对外业务直接进入已有 SDK 调用；本文不要求 App 为执行它再添加 root proof、健康快照、重复 OPEN 或缓存 Running 检查。

## 7. `root-environment` 实际做什么

阶段入口为：

```cpp
module_root::init_anti_detect_root_env(
    {storage.locator.kernel_component, storage.locator.system_component}, false);
```

该函数先执行 `set_current_root(true)`。EarlyHelper 成功后取当前 storage locator，沿原固定业务接口发送 `EARLY_FIXED (31)`、`operation=ROOT_ENV (4)`；正式执行时 `mode=exploit=value=0`。`only_print=true` 则使用既有 `value=1` 语义。

固定业务回执为 40B 的 `RequestEarlyFixedResult`：`code:i64,native_errno:i32,effects:u32,values:u64[3]`，偏移分别为 0、8、12、16。`values` 依具体业务解释；transport 状态、业务 code 和 effects 独立保留。`maplesu_request_helper_fixed_business` 优先交还已完成的业务 code，并恢复原 native errno；它没有把原生失败任意改为成功。

显式 LegacyKey 路径仍会进入其既有符号解析、metadata 读取和 publication 流程。该路径中 query/metadata 不一致可产生 `-19996`；它与现代 Helper 的 command31 原生业务错误应分别定位。仅凭阶段标题和一个数字不足以确定是哪条链。

## 8. 错误与阶段解读

| 值 | 正式定义 | 排查含义 |
|---|---|---|
| `-19999` | `ERR_MODULE_TEST_CHANNEL` | 请求/完成协议、descriptor 或实际通道失败；不是统一的权限结论 |
| `-19998` | `ERR_MODULE_NO_BOOT` | 独立原错误，保留其发生位置，不与 QUERY 形状错误合并 |
| `-19997` | `ERR_MODULE_ROOT_KEY` | 当前路由中的真实身份/凭据错误；现代模式也可使用该既有错误枚举名 |
| `-19996` | `ERR_MODULE_INTERNAL_APPEND` | descriptor/append 消费失败等实际返回；不是 query.result 的另一种编码 |
| vendor `phase=12` | `install::state::Phase::Gateway` | VendorAttempt 的 gateway 阶段；不是 errno12，也不是 publication 第12步 |
| module `stage=U,rc=-999` | 未知/尚未完成的初始哨兵 | 应沿前面实际失败定位，单独该值不证明模块已启动；与 QUERY 位集合分开 |

有完成 status 时按 `management_status` 映射，并保留 `errno=-status`。例如真实 `-EOPNOTSUPP` 可返回 channel 错误，errno 仍为 95。descriptor 本地校验的部分返回只设置 SDK code，没有重新设置 errno；此时不要用残留 errno 反推出一个原生 status。

阶段记录函数 `bootstrap_runtime.cpp::stage` 只记录并原样返回传入 SDK code，日志期间使用 ErrnoGuard。单段 `cmn/csel` 反汇编应先与同 BuildId 的实际函数和调用点绑定，再判断其业务作用。

缺失完成标记、会话关闭、quarantine、取消、身份代际改变和已完成负回执分别处理。未知写入保持 uncertain，继续协调原对象；不要通过重新发 OPEN、ROOT_ENV、COMMIT 或清缓存来猜测原操作完成。

## 9. 产物绑定与现场证据

本轮正式选定产物：

| 产物 | 精确绑定 |
|---|---|
| Helper `autorun_bootstrap` | 1,817,496B；SHA256 `ea87c90a76ad52c5f3b3f399778bee62db72a8a7ef07d839d898341841f402d4` |
| Helper buildId | `cec7d0d9b89dab4caf61907712413b50bdf84cae`；keyless=true |
| SDK archive | SHA256 `60df654347656ac638ab7a3f6b6c4e0d72a70b4883707c1ef4888dd712010faa` |
| SDK buildId | `maplesu-ultra-source-60df654347656ac6` |
| 配套 `android16-6.12` bridge | 1,110,944B；SHA256 `4e998ee5652c4805f380f017874e95ce9a5271ea9b77e15360477590eac2cac6` |

现场报告称 APK 为 Beta 100098，同时描述的 init Helper 为 1,812,496B、SHA 前缀 `C0981BCB…`。保留 APK 版本陈述；这份 Helper 的完整字节绑定仍待闭合。相同 APK 版本不会自动证明启动中的 Helper、外部自构 bridge 或已修补镜像来自相同代际。

用于定位现场问题的最小证据是：同次 boot_id 下的完整 Helper 与 bridge SHA256/size/buildId、运行中的 Helper 路径与 auth mode、失败前后原始阶段日志、实际请求 command/version/arg0 与 descriptor 的 version/length/capabilities，以及已知提交的完成回执。不记录真实 legacy 凭据、私有地址或无关账户信息。这个清单用于开发排障，不作为 App 使用功能的前置要求。

## 10. 本轮验证与剩余范围

主机验证编译了正式选定 `module_base_kernel_request.cpp` 完整 TU、真实 identity/deadline TU，并逐字提取真实 `maplesu_kernel_metadata_v2`；syscall provider 与 credential preparation 仅由 fixture 捕获，未改变主机进程权限。

14 个窄场景通过：基础与 APPEND64 的 V2 正常读、错误 Helper QUERY 位/形状、普通与凭据扩展混用、metadata cap/version/length 错配、Helper 的 `7` 错误视图、合法 `0x70426` OPEN+ROOT+TASK_STATE、固定 ROOT_ENV 成功、原业务错误/errno、原生 status，以及未知完成零重复写入。现代 Helper 各场景的 Legacy QUERY 与 legacy prepare 次数均为 0。

前一轮13/13未包含后来补入的 V2 APPEND64 正常用例；最终结果为14/14。88B模块启动文件的字段解释来自选定源审阅，没有将它的文件生命周期计入上述14个 transport 场景。

这些结果证明所述协议分支和失败签名可复现；未把 captured provider 当成真实内核执行，也未执行完整 `set_current_root` 的 namespace/cgroup 效果。本轮没有取得报告者当前 bridge、Helper 与 IMG 原件或同次开机设备轨迹，现场根因与实机修复仍开放。修正方向应以取得的首个实际错配点为准，保持签名身份、fullUID、安装代际、取消与未知提交语义，并复用已通过的其他专项回归。

选定 `android16-6.12` 组件也不等同于已完成报告者 `6.12.58-android16-6-g0a092cc0037a-abogki521987229-4k` 原图的专用 spec 与开机验收。当前报告只有镜像名称/摘要等描述，原始 IMG 的精确 ABI 与指令事实留待原件核验。
