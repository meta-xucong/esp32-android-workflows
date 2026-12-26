# M54-C1 普通UID隔离拒绝验证包（离线已签）

本独立应用 `org.phoneflow.benchneutraluid` **只验证** `org.phoneflow.benchneutral.state/state` 的普通UID读取是否被拒绝。没有网络、存储、辅助功能、注入、通讯录、系统控制、社交功能、Provider/Service/Receiver或请求权限。Android包可见性 `<queries>` 只列精确实验Provider，不扫描其他应用；不读取结果内容，包括意外成功时的Cursor只关闭。应用普通UID通过SDK `Process.isApplicationUid`、非isolated且无DUMP权限验证，再仅核对指定Provider身份。缺失/误绑不等于拒绝；只有实际固定查询抛出的 `SecurityException` 才显示通过候选标记。

标准打开实验页后按钮 `Check access once` 仅当前实例一次普通只读查询，点击后禁用；`PF-UID SECURITY_EXCEPTION` 表示真实权限拒绝。`PF-UID PROVIDER_NOT_FOUND`/`PROVIDER_LOOKUP_FAILED`/`PROVIDER_IDENTITY_MISMATCH`/`INVALID_UID_OR_PERMISSION`/`OTHER_FAILURE` 均未验证，`UNEXPECTED_SUCCESS`（包括null Cursor）是明确隔离缺口，立即停止，不展示任何Cursor内容、不继续试探权限。

离线构建：`python package_offline.py --java-home <jdk> --android-jar <SDK35/android.jar> --r8 <r8.jar> --build-tools <official Android 35.0.0 dir>`。使用既有隔离官方工具，标准APK v2/v3一次性本机自签证书，与原观察器不同；私钥与口令仅构建scratch并清理，不进入Git。精确源/二进制清单、仅DEX与资源、无权限、签名与实际篡改拒绝均经离线验证。路径见本机忽略`.local/neutral-apk-builds/`；本文件是源码流程说明，不包含真实设备标识。未安装、未执行真实普通UID测试。
