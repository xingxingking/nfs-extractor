# NFS 资源提取工具

当前版本：**2.41.0**。支持先浏览 NFS 目录，再选择文件/目录提取，或全量提取。

中文桌面界面与命令行工具。选择客户端后，软件扫描程序和包内资源引用、补充经哈希确认的名称，再调用 [hxsy-impact-server 原版解包工具](https://github.com/xingxingking/hxsy-impact-server/blob/ceb6f9f386b9f0d0639a92b74ac7e21280341ae4/src/tools/nfs_unpack.py) 完成提取。用户无需自己寻找字典。

## 功能

- 不要求客户端具有 `FileListPC.txt`；直接扫描容器记录，按当前索引定位资源。
- 目录树按需展开，大目录每批显示 500 项；选择文件夹时包含全部子文件，无需逐个展开。支持 Ctrl / Shift 多选与全量提取。
- 可手动导入路径字典。默认直接读取当前客户端的索引、清单和资源引用。
- 自动扫描 `game.bin` 等客户端程序、散文件和 NFS 中的配置、界面布局、场景、模型/动画引用，将双哈希验证成功的名称写入本次计划。
- 支持 JSON 名称字典、JSONL 提取清单、每行一个路径的 TXT、GameDataFileList 和文件列表 CSV。
- 使用完整路径的 64 位哈希及文件名前四字符的容器哈希确认名称，冲突时报错。
- 可扩展 `translate`、`en_`、`jp_` 和部分本地化编号候选；不能保证恢复所有名字。
- 全量提取后逐文件回读大小和 SHA-256，生成机器可读清单和校验报告。
- 拒绝覆盖已有结果；不修改客户端，不自动删除文件。

可直接选择 `packageindex` 文件，工具会从同一客户端目录下的 `nfs/` 读取实际压缩数据。全量提取覆盖当前索引的全部记录，无法确认原名的资源仍会完整写入 `unknown/`。

## Windows 界面

源码运行需要 Python 3.11 或更新版本以及 Tk（Windows 官方 Python 安装包通常自带），无需第三方运行依赖。

双击 `Start.cmd`，或执行：

```powershell
python -X utf8 app.py gui
```

1. 选择客户端目录，或点击“选择索引…”选中其中的 `packageindex`。
2. 点击“1. 读取 NFS 目录”，从当前客户端恢复路径并显示资源目录树。
3. 展开目录，使用 Ctrl / Shift 选择文件或文件夹；选择目录包含所有子文件，包括未展开或尚未显示的条目。
4. 选择新的结果保存位置，点击“2. 提取选中文件 / 目录”；如需全部资源，点击“全量提取”。两种提取都会自动回读校验。

读取目录阶段只保存索引计划和名称字典，不写出解压资源文件。为查找原名线索，软件需要在内存中解压部分配置、布局、模型等内容。GUI 的计划保存在软件旁 `.local/plans/`，不混入提取结果。

如需使用已有路径，先点击“添加字典…”，再读取目录。默认不载入内置字典、历史缓存或自定义字典目录。

Steam 版 Aura Kingdom Impact 本地样本通过免字典审计，124,208 个索引条目的原始路径均已确认。开发时用旧版 PKG 索引核对了遗留命名，运行时通过当前客户端的资源内容和包内哈希验证这些路径，无需旧版文件。其他客户端版本的覆盖率以实际扫描结果为准。

`NFSExtractor.exe` 无参数启动同一界面；带参数时可作为命令行工具。
为保留命令行诊断，Windows 可执行版会附带控制台窗口。

## 命令行

```powershell
# 一次执行扫描、名称恢复、提取、校验
python -X utf8 app.py run --source 'D:\Games\ASTA\packageindex' --output 'D:\Exports\ASTA-new'

# 先查看名称恢复覆盖率；不写出资源内容
python -X utf8 app.py plan --source 'D:\Games\ASTA' --plan 'D:\Exports\ASTA-plan'

# 按已审核的计划提取，再单独校验
python -X utf8 app.py extract --source 'D:\Games\ASTA' --plan 'D:\Exports\ASTA-plan' --output 'D:\Exports\ASTA-new'
python -X utf8 app.py verify --output 'D:\Exports\ASTA-new'

# 只提取计划中选定的资源哈希（可重复 --select），随后校验
python -X utf8 app.py extract --source 'D:\Games\ASTA' --plan 'D:\Exports\ASTA-plan' --output 'D:\Exports\ASTA-selected' --select '0fb22acbc019528f'
python -X utf8 app.py verify --output 'D:\Exports\ASTA-selected'
```

`--names` 可重复添加路径字典。未传入时只扫描当前客户端。`run` 的计划目录自动为输出目录名加 `_plan`。`extract` 使用已有计划，不重新搜名，也不隐式执行回读；完整操作请用 `run`。
名称字典只作为数据解析，不执行其中的代码。JSON 格式示例：

```json
{
  "一个16位十六进制资源哈希": {"dir": "ui/background", "name": "example.dds"}
}
```

也可以使用 JSON 字符串数组或 TXT：每行一个 `目录/文件名`。名称必须是安全的相对 ASCII 路径。
哈希不保留大小写，确认后的路径统一输出为小写。

## 字典来源、更新与补充

基础字典的 80,151 个有效名称来自用户已有的 `recovered_dictionary.json` 和 `folder_name_dictionary.json`；另从本地客户端清单、包内资源引用及本地化命名规则补充了 353 个，经哈希验证共得到 80,504 条路径。仓库仅包含清理后的相对路径列表，使用 gzip 压缩；不包含游戏素材、用户路径或原始分析文件。

客户端更新后仍可沿用旧字典。名称及目录未变的资源通常可以继续匹配；新客户端中不存在的条目会被忽略，新增或改名的资源需要补充候选。软件每次都会根据当前索引重新验证，不按旧字典强行命名。

默认自动补充流程：

1. 读取客户端索引和文件清单。
2. 扫描客户端文件列表、程序中的 ASCII/UTF-16 路径字符串、包内配置/布局/场景及模型引用。 同时读取程序中的目录片段和文件名格式，并从地图及模型头部恢复关联文件、地形瓦片和同系列编号。
3. 验证完整路径和容器哈希，并尝试从文件名引用、本地化目录和编号规则恢复路径。
4. 将本次确认的路径和证据保存在计划目录中。

如果你恰好有其他来源的字典，也支持手动补充（非必需）：

1. 从新版客户端文件列表、配置、界面布局、场景脚本或程序资源引用中查找完整路径。
2. 保存为 UTF-8 文本，每行一个 `目录/文件名`，例如 `ui/background/translate/jp_e00103.dds`。候选必须包含目录，不能只有文件名。
3. 在界面点击“添加字典”，保留旧字典并加入新增文本；命令行可重复传入 `--names`。
4. 可先执行 `plan`，检查 `summary.json` 的 `confirmed_names` 与 `unresolved_names`；只有通过哈希校验的候选才会确认。
5. 选择新的输出目录提取。新的计划目录会导出合并去重后的 `confirmed-paths.txt`，下次只需导入这份清单。

只有未知资源哈希或图片内容，通常无法直接得出原始文件名；图片含义可以提供搜索线索，但不能当作原名证据。自动补充从你选择的本地客户端取得线索，不执行客户端程序，也不联网抓取未知来源的字典。单个散文件超过 64 MiB 或包内文本候选超过 24 MiB 时跳过内容扫描；跨目录匹配按资源容器分组进行，只有同时匹配路径哈希和容器哈希的路径才会登记。此版本不对已有提取目录原地补名。

## 输出

```text
ASTA-new/
  named/                  # 已确认的相对目录和文件名
  unknown/                # 尚未确认原名的完整资源内容，按哈希命名
  manifest.jsonl          # 来源容器、偏移、长度、输出路径、SHA-256
  summary.json            # 提取和名称覆盖率统计
  readback-verification.json
ASTA-new_plan/
  manifest.jsonl
  summary.json
  confirmed-paths.txt     # 可再次导入的名称清单
  unresolved-names.json
  automatic-name-evidence.json # 自动搜名统计、成功条目和线索来源
```

`unknown` 不表示解压失败。索引保存哈希而非可直接读取的完整文件名；缺少匹配的名称清单或引用时，软件不会编造名字。
选择提取的 `summary.json` 中，`index_entries` 表示本次选择数量，`source_index_entries` 表示原客户端的总资源数；全量与选择提取都保留逐文件来源和 SHA-256。
只提取当前 `packageindex` 的有效记录，不将包内历史记录混入结果。
执行中断后保留部分输出和清单。此版本不提供续传或自动清理；重新执行时选择新目录。

## 本次 ASTA 资料与边界

该流程在一次本地 ASTA 提取中处理了 80,527 个当前资源，80,504 个名称得到验证，23 个仍未确认；全量落盘 SHA-256 校验通过。
这些数字是该样本和字典组合的结果，不是任意客户端的保证。新软件的检查记录见 `VALIDATION.md`。
客户端版本是否适配某个服务端，与资源能否解压是两件事。

仓库不包含游戏本体、解压素材、账号资料或本机路径。基础字典随软件提供，运行时新增字典和用户设置不提交到 Git。

## 构建

```powershell
powershell -ExecutionPolicy Bypass -File .\build.ps1
```

产物：`dist/2.41.0/NFSExtractor/NFSExtractor.exe`，整个 `NFSExtractor` 文件夹需要一起分发。
Windows 构建使用 PyInstaller 和系统自带的 .NET Framework C# 编译器。打包版附带 `TailMatcher.exe`，用于加速核对从当前客户端生成的文件名变体。直接运行源码时，如无编译产物则使用 Python 标准库完成匹配。上游原版文件及许可见 [THIRD_PARTY.md](THIRD_PARTY.md)。

## 开发检查

```powershell
python -m unittest discover -s tests -v
```

测试使用合成的小型 NFS 数据覆盖对齐、历史记录、名称恢复、冲突、输出路径和内容篡改，不需要游戏文件。
