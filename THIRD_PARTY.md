# 上游解包内核

`vendor/tools/nfs_unpack.py` 和 `vendor/tools/nfs_tables.py` 原样来自：

- 仓库：https://github.com/xingxingking/hxsy-impact-server
- 提交：`ceb6f9f386b9f0d0639a92b74ac7e21280341ae4`
- 许可：MIT，原许可见 `vendor/LICENSE`。
- `nfs_unpack.py` SHA-256：`f35a15af0b4c8f70fc2b50305d4c85f95ad8eff11bd0d3c1b64711c62f94a243`
- `nfs_tables.py` SHA-256：`7f588cd93563f8c09a3a5ba5a108c8085369b0617754a1638a942c9defff207b`

本项目生成上游支持的 inventory plan。全量提取调用 `nfs_unpack.unpack`；选择提取用同一原版 `read_resource` 解压函数及 `save_payload` 写出函数处理选中的记录。
NFS 解压、压缩流完整性和长度校验由原版内核执行。本项目增加扫描、名称字典输入、名称候选扩展、中文界面和落盘回读校验。
不导入或运行用户名称字典旁边的旧解包程序。
