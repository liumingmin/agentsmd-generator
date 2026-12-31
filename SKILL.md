---
name: agentsmd-generator
description: 分析仓库源码、测试和配置，生成或更新带源码证据的 AGENTS.md 项目导览及分层模块说明。用于项目说明、模块功能梳理、代码导航和维护已有导览文档。
---

# AGENTS.md 项目导览生成器

根 `AGENTS.md` 提供项目地图和修改入口，模块文档解释行为、接口与协作。说明应回答“什么输入触发什么处理、有哪些限制、如何验证”，并能回溯到当前源码；不将符号清单直接改写成功能保证。

## 默认交付目标

用户要求生成/完善项目或模块说明时，默认完成约定范围内所有模块的源码阅读与功能梳理，最终使用 complete 交付检查。仅当用户明确要求抽样、快速概览或部分交付时，才以 sampled 作为交付目标。大项目可分批阅读并持久化进度，批次是过程状态；继续处理剩余文件和模块，不能以规模大、候选已有三个位置或草稿校验通过为由结束任务。

如果确有文件不可读、缺少必要输入等阻碍，如实说明具体范围和原因，保留未完成状态。不能只删除“抽样审阅”字样、将 scope 改为 complete 或刷新哈希来宣称完成。

## 1. 统一范围，提取索引

读取目标仓库已有 `AGENTS.md` 和目录级指令。保留人工维护的约定与无关内容；已有管理标记时只更新对应区块。不将本技能自身当作待分析项目。

所有分析使用同一项目根。Python 需要 3.10+；含 Go 时需要 Go 1.24.3+。优先运行统一入口，生成一次扫描清单后传给所有索引器：

```bash
python3 <skill_dir>/scripts/analyze.py --root <项目根>
# 如需确保 JS/TS 使用语法树，显式要求本地 TypeScript 编译器：
python3 <skill_dir>/scripts/analyze.py --root <项目根> \
  --js-parser typescript --typescript <本地typescript模块目录或typescript.js>
```

统一入口输出 `.agentsmd/{selection,context,index,ast,module-candidates}.json`，无 Go 时不生成 `ast.json`。报告保存在不可变的 `snapshots/<版本>/` 中，通过一次原子切换 `current.json` 发布整组结果；分析中检测到源码变化则不发布。逻辑路径 `index.json` / `index.old.json` 仍供配套工具使用，查看真实 JSON 使用 `snapshots.py show` 或 `path`，不要将逻辑引用文件直接当报告解析。历史版本会保留，工具不会自动清理。不会覆盖人工审阅的 `modules.json` 或 `evidence.json`。已有 Go 分析器可用 `--goast <绝对路径>` 复用。

扫描默认尊重 Git 已跟踪文件及未忽略的未跟踪文件，另排除依赖、构建产物与分析产物。非 Git 快照仅应用显式排除策略；不得宣称应用了 `.gitignore`。额外排除使用重复 `--exclude`，配置可写在 `.agentsmd/config.json`，格式见 [分析产物与校验](references/analysis-artifacts.md)。文档更新不会把生成的 `AGENTS*.md` 再纳入分析输入。

扫描 scope 分别保存命令行选项来源 `options` 和合并后的 `policy`。复核范围时，沿用明确的命令行选项并重新读取当前配置，不能把旧 policy 当作额外排除项重新传入。完整交付要求每份索引具备可重建的扫描范围；旧报告缺少 scope、清单哈希或选项来源时，先重新分析并核对地图。

先检查 `diagnostics`、`notices`、扫描策略与各索引文件数。解析失败和不支持的语言需要手动检查，不能据此断言项目没有某能力。各索引使用同一清单，但只索引各自支持的语言；`context.json` 包含更广的项目资产。

- Go/Python 使用 AST，包含精确声明范围和位置无关的符号指纹；Go 包含所有扫描到的构建变体，需要结合 build constraints 确定适用平台。不执行目标项目或类型检查。
- JS/TS 自动尝试本地 TypeScript 编译器和 Node，提取多行函数、局部声明、对象/返回对象方法、箭头函数、CommonJS 对象导出和语法指纹。按最近的 tsconfig/jsconfig（或 `--tsconfig`）解析明确配置的路径别名与 reexport；解析配置及其哈希随索引保存，无法确定的动态目标单独列出。依赖不可用时 `auto` 模式明确报告正则降级；`typescript` 模式直接失败。不自动安装依赖、不执行目标模块。导出元数据不等于完整公共 API 契约。
- Java/Kotlin/Rust/C/C++/SQL/proto/shell 及降级的 JS/TS 仅有正则声明候选：`line_quality: approximate`、`exported: null`，没有完整函数范围或语义指纹。其他源码仍进入模块归属检查。
- `routes` / `crons` 只是候选。必须核对注册调用、路由组前缀、中间件、启用配置、调度时区，不能直接写成已启用接口/任务。
- `context.json` 发现 manifest、CI、迁移、配置与入口候选。`go.mod`、`package.json` 和构建目标可提取部分事实；JSON 事实通过 `json_pointer` 定位，其他内容自行阅读。

## 2. 审阅模块地图与分层

首次生成时审阅 `.agentsmd/module-candidates.json`，结合真实包边界、工作区 manifest 和职责调整，再保存为 `.agentsmd/modules.json`。已有正式地图时先按“增量更新”核对版本和源码归属，保留现有地图与证据。候选按目录划分，不能直接当作业务模块。核对边界后在 `delivery.scope_confirmed` 记录结果；这是助手的审阅记录，不额外要求用户批准。允许合并小包、重命名文档和调整边界，但每个源码文件（含测试、生成代码和未支持语言）必须恰有一个归属。

默认超过 64 个非生成文件或 500 个非生成符号时，尝试按子目录递归拆分；通过 `--max-files` / `--max-symbols` 调整。父文档说明职责、整体流程和子模块入口，子文档解释具体实现；文件只由直接所属模块持有，不在父子中重复计数。同目录大模块会标记 `needs_manual_split`，按核实的接口/职责分组，不任意按文件数量切块。父子文档互相链接，根文档保留导航。

```bash
# 仅检查归属；候选文档尚未编写时可用
python3 <skill_dir>/scripts/modules.py check --root <项目根> --no-docs
```

文档框架可由脚本生成预览，包含父子导航、实际统计、候选源码行号和状态为 unknown 的证据草稿：

```bash
python3 <skill_dir>/scripts/draft.py --root <项目根>
# 预览位于 .agentsmd/drafts/，modules.draft.json 与 evidence.draft.json 配套使用
# 默认继续已有会话；需要新基线时，从最终地图在空目录新建
python3 <skill_dir>/scripts/draft.py --root <项目根> --new-preview --out-dir .agentsmd/drafts/next-review
# --write 仅刷新已有正式文档的导航和统计。初建、旧版重建和补行请使用预览及第 6 节的转正流程
```

生成前检查全部目标：只允许地图声明的 `AGENTS.md` / `AGENTS.<模块>.md`，拒绝源码/其他文档、路径别名或重复目标、符号链接及共享硬链接；预览只写 `.agentsmd/drafts/`。首次生成时初始化语义章节。后续重跑刷新导航、统计并为新增能力补行，保留已编辑的严格表格和 claim。

导航管理区使用一对顺序正确的 `agentsmd:draft-navigation` 和 `agentsmd:enddraft-navigation` 注释。注释内标记前后的空白不影响配对，刷新时原位更新。两端标记均放在 Markdown 表格外，与 claim 区块完全分开。管理区内可包含完整的统计表。代码示例、块级或嵌套的 `<pre>` 和 HTML 属性里的标记不参与配对。缺少整个管理区时脚本会追加。如果标记位置无效、缺一端、反序、重复，或未闭合示例导致新管理区无法识别，整批停止写入。

**模块审阅状态以 `review.scope` 为唯一来源。** 在地图中维护已读文件、排除项及原因，调整后用当前预览地图重跑 `draft.py`。生成器在“模块地图”或“审阅状态与源码统计”标题下写入 `审阅状态：…`。保留这一行，管理区外不再另写阅读范围、审阅进度或状态字段。

同版本重跑以磁盘上的预览地图、ledger 和最初目标基线为准，不从最终地图刷新基线或覆盖预览的阅读/测试记录。布局、范围或会话元数据不兼容时停止，先核对合并；新会话必须使用 `--new-preview` 和未占用的输出目录，不复用旧正文建立新基线。显式指定预览地图时，默认沿用其中的预览目录。

自动草稿不确认功能，也不改变阅读状态；必须阅读候选实现后重写待核实说明。不要把生成的导航/待核实段落作为完整项目说明交付。

候选位置排除注释和字面量内容，再按输入、成功、失败、配置方面分别匹配；仍需核对实际分支。JS/TS 必须有有效 TypeScript AST 保存的排除范围，涵盖注释、字符串、正则、整个模板及 JSX（含内部插值与处理器）；缺少该元数据的旧索引需重建。不支持的语言或无法可靠分词时不给候选，未匹配时明确缺少候选，不用首段源码填充。批量生成会保存暂存内容和恢复日志；普通失败回滚，中断后先运行 `draft.py --root <项目根> --recover`。恢复遇到用户后续编辑会报告冲突，不覆盖该编辑；恢复完成前禁止继续生成或交付。

预览记录最终文档路径及原目标指纹。每个预览文档的路径必须精确等于 `preview.directory` 下的 `final_document`。子目录中的其他会话不能混用。生成后，在预览的 `modules.draft.json` 和 `evidence.draft.json` 中维护阅读、能力、测试与证据记录。修改正式地图不会更新已有预览。

从 `strict-v3` 正式地图新建预览时，使用该项目的正式证据。后续命令用 `--map` 指向预览地图，默认使用该会话的清单。生成时用 `--ledger` 指定的副本必须存在，项目根目录、模块和文档路径须与输入地图一致。恢复预览时还须保留已有结论 ID 及其模块归属。完成阅读后按第 6 节校验、转正。

尚无正式地图时可用候选地图建立预览。已有正式地图时，沿用新版正文或执行 `--write` 必须使用与 `.agentsmd/modules.json` 内容一致的地图。继续审阅时直接更新会话内的 `modules.draft.json`。发现地图副本和当前文件不一致时，先核对差异，避免恢复已撤回的确认。

链接迁移只改写本地路径，原样保留查询参数、锚点及其 Markdown 转义，也保留标签、标题和代码示例。普通链接、图片和引用式链接使用同一读取逻辑。claim 的引用定义可以放在文档其他位置，但目标和行号仍须与 ledger 对应。校验、导航和增量复核也解析这些引用，不能用行内代码中的链接示例充当源码证据。

## 3. 逐模块完成阅读

区分三种覆盖：**源码归属、实现阅读、实际测试执行**。模块地图初始 `review.scope` 为 unreviewed。阅读过程尚未完成时保留 unreviewed/sampled；达到完整要求后用 complete，并在 `reviewed_files` / `exclusions` 中逐一交代所有归属文件，排除项必须有原因，入口/核心实现必须在实际阅读列表内。为每个有直接源码的模块记录读过的公共入口/声明与核心实现文件，并记录测试是未审阅、未运行、通过、失败、未发现还是不适用及原因。逐个核对已登记入口，用已确认结论中的入口、实现、被调用方、接口或测试断言证据说明它提供的能力。仅以 caller 引用某文件时，还需核对该入口自身的职责。多个入口可以通向同一能力；只负责转发或装配的入口可在 `review.supporting_entrypoints` 记录路径和具体职责。纯数据/接口模块以对外声明作为入口；无运行流程时说明这一点。

用资产清单查找 README/设计、配置、测试、CI、Dockerfile、迁移和 proto。围绕每项主要能力追踪：**入口/调用方 → 校验与分支 → 核心处理 → 存储/外部调用 → 结果或错误**。查找真实调用点确认反向协作；只有 import 依据时称“导入依赖”。以模块 files 为待办清单，逐文件阅读公共入口、内部实现与辅助逻辑，核对相关配置和测试断言，再归纳实际能力；不能只阅读自动候选或首个入口。将已读文件、尚未解决的能力方面及剩余模块写入当前预览地图，继续下一批。exclusions 只用于有明确理由的非阅读对象，不能因文件多、时间不足而排除未读业务实现。不能用文件归属率替代功能理解程度。按模块登记主要能力清单 `review.capabilities`，每项记录 input、success、failure、configuration 四方面的结论 ID。covered 项引用已确认且属于该能力/方面的 claim；不适用项填写 not_applicable 及原因，未确认项不能用于完整交付。纯声明模块无需编造运行流程，但仍要解释哪些方面不适用。阅读记录使用 `source_hashes` 绑定模块全部归属源码（包括排除文件）的当前内容。完成实际阅读/复核后，显式记录指定模块：

```bash
python3 <skill_dir>/scripts/modules.py record-review --root <项目根> --map <项目根>/.agentsmd/drafts/modules.draft.json --module <模块ID>
# 多个已复核模块可重复 --module；不自动提升 scope、结论确认状态或测试结果
```

源码内容或归属变化都会使旧阅读记录失效，包括删除或移走最后一个直属文件。复核变更，更新文件处置、能力清单和文档，再运行 `record-review` 并重新确认受影响的章节。始终没有直属源码的概览节点无需补录空快照。重新分析、生成草稿和捕获证据均不会刷新阅读记录。旧地图缺少必要哈希时必须补录。

测试通过/失败记录还须绑定执行时的源码、测试、配置及依赖清单指纹。确需运行且命令在授权范围内时，可用 `teststate.py --root <项目根> --map <项目根>/.agentsmd/drafts/modules.draft.json --module <模块ID> --cwd <项目内目录> -- <命令及参数>` 实际执行并登记；不通过重建索引或 record-review 刷新测试记录。旧记录或输入变化后的结果仅作历史结果，当前版本可如实记录 not_run 及原因；不为生成文档自动运行集成测试。

```bash
python3 <skill_dir>/scripts/hotspots.py --ast <项目根>/.agentsmd/ast.json
python3 <skill_dir>/scripts/callgraph.py --ast <项目根>/.agentsmd/ast.json --root <项目根>
```

热点分别报告 production/test/generated，不把生成分发器或测试辅助函数当作生产业务热点。规模只提示阅读优先级，不证明性能瓶颈。Go 导入图支持嵌套 module；增量影响还解析 JS/TS 相对 import/reexport 和基础 Python import，JS/TS 别名依据编译器配置解析，不猜测运行时调用。

## 4. 编写模块文档，绑定证据

读取 [模块文档模板](references/module-doc-template.md)。模块必须交代职责与目录、功能点、入口与调用流程、依赖协作、测试与验证。“功能点清单”逐项说明地图登记的主要能力。

新建和更新文档统一采用 `strict-v3`。保留脚本生成的 `<!-- agentsmd:content 章节ID -->` 和 `<!-- agentsmd:endcontent -->`，把两者之间的 placeholder 区块连同提示替换为审阅后的正文。章节标题由作者选用，脚本按区块 ID 识别。**普通段落、列表和表格不会自动获得交付资格。**

有直接源码或已登记能力的模块（包括根模块）在 `behavior` 区块内放置一张固定四列表格。下例中的行号应按实际实现替换。

```markdown
<!-- agentsmd:content behavior -->

| 能力 ID | 功能名称 | 行为说明 | 源码证据 |
| --- | --- | --- | --- |
| `run` | 单项计算 | 校验输入，非负数返回原值加一，负数抛出异常。 | [src/service.py:L1-L3](src/service.py#L1-L3) |
<!-- agentsmd:endcontent -->
```

- 从草稿开始，能力 ID 在模块内唯一，区分大小写，仅使用英文字母、数字和 `_.:-`。每个 `review.capabilities[].id` 恰好一行。名称用于展示。标题、依赖、列表、章节链接和其他位置的 claim 均不能补足缺行或空白说明。
- 行为说明列只写已核实的业务行为，交代触发条件、输入、处理、输出或副作用和重要失败分支。业务中的抽样要说明对象、条件及结果。把阅读进度和未覆盖范围记入地图，复杂流程和异常处理可另写小节。单元格内的竖线写成 `\|`。
- 源码证据列至少填写一条本能力已登记的 confirmed claim 引用，路径和行范围精确一致。多条链接可用顿号分隔。只使用可见的 Markdown 链接，不在该列写 HTML、图片、注释或代码示例。claim 另起区块，保持原有结论 ID，在地图对应能力的单一 covered 方面和 ledger 的 `module`、`capability`、`aspect` 中双向绑定。
- 结论 ID 仅使用英文字母、数字和 `_.:-`。在整张地图的所有 `aspects.<方面>.claims` 中，每个 ID 最多出现一次，包括 `pending` 方面。主结论可以引用本能力对应方面的同一 ID。主结论和 covered 方面引用的每个 ID 都必须存在于配套证据清单，且所属模块、能力和已登记的方面一致。抽样交付保留的 `unknown`、`inferred` 记录同样核对归属。根模块和父模块即使没有直属源码，只要写了已确认结论，也要在本模块登记对应能力和方面。完整交付须完成全部能力审阅。
- 根文档确认 `purpose`、`architecture`、`commands`，有直接源码或登记能力时再确认 `behavior`。其余模块确认 `responsibility`、`behavior`、`collaboration`、`tests`。无直属源码的父模块也须说明整体职责和协作。
- 真实未核实事项保留在独立的 `<!-- agentsmd:pending -->` 与 `<!-- agentsmd:endpending -->` 之间，向读者说明原因。content、pending、claim 和导航区块互不嵌套，各自的起止标记独占一行。**pending、unknown、inferred、生成导航和未确认章节均不计入已核实内容。**
- 完整和抽样交付都须先核对模块边界并设置 `delivery.scope_confirmed=true`。完整交付时，有直属源码的模块须声明 `review.scope=complete`。无直属源码的概览节点可省略范围或保留 `unreviewed`。任何节点显式声明 `sampled` 都会阻止完整交付。地图声明完整交付时，`--write` 刷新正式导航前也会检查这些范围。
- 抽样交付中，`review.scope=complete` 的模块仍须逐章通过完整检查。有直属源码时，入口、实现、测试处置记录和已确认的主要证据缺一不可。
- 抽样交付中的其余文档须有一个显式确认的章节（含功能表）或通过证据校验的本地 confirmed 结论。未核实的行为和证据格留空。为每项登记能力填写 `title`。保留的主结论须绑定当前能力的适用方面，pending 方面只保留 unknown 或 inferred 结论。
- 对有直属源码的模块，抽样交付同样检查阅读快照。即使所有章节均为 `pending`，只要该文档有已验证的本地结论，就须保留覆盖全部归属源码的最新快照。将范围改回 `unreviewed` 也不能跳过检查。
- `behavior` 按整张功能表确认。先逐行核对已填写的行为和源码证据，新增或修改行后重新核实。未确认的自由正文不能代替必需章节。
- 章节、行为说明和 confirmed 结论都须有可见正文。标题、表头、列表编号、引用前缀、图片和 Markdown 链接不计入正文。列出证据时，在链接之外写清已核实的事实。
- 脚本只检查结构、显式确认、指纹及证据一致性，不根据关键词、签名或句式判定业务语义。审阅者要自行排除进度说明、候选位置、空泛描述和仅有签名的条目。

**每条源码证据必须包含路径和行号。** 全文使用可见、可点击的项目根相对路径、真实行号和对应锚点，例如 `[src/service.go:L20-L42](src/service.go#L20-L42)`。多行标注起止行，链接目标相对文档所在目录。claim 外仅作整文件导航时，可用文件名或项目根相对路径作标签并省略锚点。claim 内的引用须与证据清单的 `path`、`line` 和多行时的 `end_line` 逐一对应。引用式链接的定义与前面的正文、列表或引用段落之间留空行。把证据放在可见的 Markdown 正文中，避开代码示例、原始 HTML 块、HTML 属性和隐藏元素。表格内的 `<pre>` 示例仅影响所在单元格，结束示例不会解除外层元素的隐藏状态。块级注释结束后另起一行写证据。

重要结论使用 Markdown claim 区块，并在 `.agentsmd/evidence.json` 保存结构化证据。具体格式、角色要求和命令见 [分析产物与校验](references/analysis-artifacts.md)。至少为每个有直接源码的模块绑定一条已确认的主要行为/流程；纯声明模块可使用接口结论，纯测试模块可使用断言结论，避免编造运行流程；有多项主要能力时分别记录。证据清单只覆盖显式登记的结论，不宣称校验了整篇自由文本。

- 紧凑列表项正文中的 `<ins hidden>`、`<span hidden>` 可以跨过子标题、引用块和嵌套列表，直至显式闭合或该项结束。宽松列表按段落边界处理。`<strong hidden>`、`<em hidden>` 等格式标签可能继续隐藏下一列表项或引用块外的内容。先闭合各层隐藏标签，再写源码链接和状态说明。`<iframe>` 内的 Markdown 链接不能作为证据。
- claim 起止标记各写一行，成对使用，避免重复或嵌套。每个实际的 claim 区块都必须在本文件对应的证据清单中登记，`agentsmd:` 后的空白不改变标记含义。任何 Markdown 表格的表头和数据单元格都不能开启或结束 claim。区块内可放完整的补充表格，功能清单仍须单独放在 `behavior` 区块内。同一行的多个管理标记也会逐一检查。修改 claim 内的文字或代码示例后，先核对改动，再重新捕获证据。示例不能代替行为说明或源码链接。
- 行为结论引用实现；跨模块流程同时引用 caller/callee。按主要能力的输入校验、成功结果、失败/边界分支和配置条件分别写聚焦的结论，用 `capability` 与单一 `aspect` 绑定；不要用同一条笼统成功说明填满四方面。
- 配置结论同时引用配置来源和读取逻辑；接口和测试结论分别引用声明/实现及测试断言。
- `confirmed` 的每个源码文件都要列入其归属模块的 `reviewed_files`，包括跨模块调用和测试证据。排除项不能作已确认依据。每条已确认结论在自己的 claim 区块内用可见正文写出行为、接口或断言，再附源码引用。`inferred`、`unknown` 必须有原因，并在可见文案中写明“推断”或“待核实”。抽样状态由导航管理区显示。注释、代码示例、链接目标、引用定义及其标题、图片和隐藏内容都不能代替状态说明。
- 源码/测试/当前配置优先于 README 和注释；冲突时指出差异。依赖存在不等于已启用，发现测试不等于通过或覆盖全部分支。只记录配置键与必要的非敏感默认值，不输出凭据。

## 5. 编写根文档

根文件保留项目级信息并链接详细说明，避免重复子模块的全部接口：

- 项目定位、分析版本、语言及扫描限制。
- **模块地图**：职责、实际目录、公共入口与子模块文档；标出共享库、部署、测试资产和未审阅范围。
- **架构与数据流**：主要运行流程、模块协作、外部资源及结果；动态/未确认环节明确标注。
- **构建/运行/测试**：命令工作目录、工具/服务前提、配置来源和产物。区分“配置声明的命令”和“本次执行通过”；不为生成文档启动服务或执行部署。
- 项目约定、修改导航、测试现状、待核实问题及既有设计/部署文档。

统计分别列出资产文件数、各语言索引文件数/符号数、Go 包与其他语言目录分组，另列 production/test/generated。分类互斥，测试中的生成文件归入 test 并保留 generated 标记。不要无依据相加。显式统计标记可包含 `file_count`、`package_count`、`symbol_count`、`by_category`，示例见校验参考；可见表格仍需人工对照。

## 6. 校验与交付

完成阅读后在当前预览地图设置 `delivery.mode=complete`，如实填写阅读记录和能力方面。核实每条结论，移除 `agentsmd:draft-claim` 及候选提示，填写正文、引用和 ledger，明确将已核实项设为 `confirmed`。只为已实际复核的新结论或变更结论传入 `--confirm-claim ID`，多条可在同一次 capture 中重复该参数。单改状态或普通 capture 无法产生新确认。

运行 `evidence.py capture` 时须选用 `strict-v3` 地图。旧地图可用 `evidence.py check` 只读核查，更新证据前按“增量更新”一节重建预览。`--draft` 指定输入，`--ledger` 指定写入目标，脚本分别检查两者的归属。写入正式或预览配套清单时，所选地图的内容须与该清单当前的配套地图一致。预览捕获不能写入正式清单或其他会话的配套清单，正式文件由 `--promote` 一并更新。

转正以 `preview.directory` 下的 `modules.draft.json` 和 `evidence.draft.json` 为准。传给 `--promote` 的地图和证据副本须分别与这两个文件的 JSON 内容一致。捕获和转正都会在写入前复查本次校验读取的正文和源码，转正还会复查扫描范围。发生冲突时保留原文件，先复核变化，再重新捕获或转正。

按顺序刷新导航、捕获证据、确认章节、校验和转正。下例假定根文档无直属源码，仅有一个 `storage` 模块及一条新结论。按实际模块 ID 和结论 ID 调整并逐模块执行。

```bash
python3 <skill_dir>/scripts/draft.py --root <项目根> --map <项目根>/.agentsmd/drafts/modules.draft.json
python3 <skill_dir>/scripts/evidence.py capture --root <项目根> --map <项目根>/.agentsmd/drafts/modules.draft.json --ledger <项目根>/.agentsmd/drafts/evidence.draft.json --confirm-claim storage-save
python3 <skill_dir>/scripts/review.py confirm-section --root <项目根> --map <项目根>/.agentsmd/drafts/modules.draft.json --module . --section purpose --section architecture --section commands
python3 <skill_dir>/scripts/review.py confirm-section --root <项目根> --map <项目根>/.agentsmd/drafts/modules.draft.json --module storage --section responsibility --section behavior --section collaboration --section tests
python3 <skill_dir>/scripts/verify.py --root <项目根> --modules <项目根>/.agentsmd/drafts/modules.draft.json --evidence <项目根>/.agentsmd/drafts/evidence.draft.json --delivery complete
python3 <skill_dir>/scripts/draft.py --root <项目根> --map <项目根>/.agentsmd/drafts/modules.draft.json --promote
python3 <skill_dir>/scripts/verify.py --root <项目根> --delivery complete
# --strict 只将警告也判为失败。文档格式由地图记录，自定义预览目录须替换所有配套路径
```

转正默认要求完整阅读、能力清单、正文与已确认的证据在写入前通过检查；失败时继续修正，不改用 sampled 绕过。转正将人工预览正文、最终 modules.json 和 evidence.json 一起写入，重定位链接；原目标有其他编辑时拒绝覆盖。它不提升阅读/测试/结论状态，不刷新源码指纹。只有用户明确要求部分交付时，才在地图记录 delivery.mode=sampled，并在转正及前后校验命令中显式使用 --delivery sampled；未完成模块须可见。

校验未指定 --delivery 时沿用地图的 delivery.mode。地图声明 complete 时，即使省略参数或传入较弱模式也执行完整检查，显式模式与地图不符会报错。转正前对预览及重定位后的文档都执行引用、链接、索引新鲜度和显式统计检查。引用同批次文档、模块地图或证据清单时，按拟写入内容检查行号和证据指纹。文件系统确认指向同一文件的大小写或 Unicode 别名也按此处理。新文件请使用地图中的精确路径。检查失败时整批不写入。

有模块地图时，只检查地图声明的交付文档，避免把仓库中另有用途的指令/模板当作项目导览。无地图时兼容递归检查 `AGENTS*.md`。校验包括引用行范围、链接目标、索引新鲜度、扫描范围、显式统计、模块唯一归属、父子导航、阅读记录、证据区块与源码指纹。`--require-reviewed` 等同于 `--delivery complete`：要求 delivery.mode=complete、边界已核对、完整文件处置、已审阅主要能力清单及四方面证据、真实测试处置。用户明确要求的抽样交付使用 `--delivery sampled` 并在地图记录实际范围，不能因一个入口和一条结论通过就声称完整。旧地图仍可用于草稿检查，但必须补齐这些字段才可完整交付。

完整交付拦截遗留的 `agentsmd:placeholder` 和 `agentsmd:draft-claim`。正文、可见范围、实际链接目标、关联结论、源码快照或测试记录变化后，先复核变更的结论，再用 `review.py confirm-section` 确认受影响的章节。根模块的测试记录绑定 `commands`，其他模块的测试记录绑定各自的 `tests`。外层 HTML 也可能改变区块内的可见内容。生成、更新阅读记录和捕获证据都不会自动确认章节。

引用式链接和图片的确认还绑定区块内的使用位置。同一地址从一个标签改绑到另一个标签时，需要重新复核。升级后，旧版 `strict-v3` 中使用引用式链接或图片的确认可能过期。先核对引用并用 `--confirm-claim ID` 重新确认受影响的结论，再确认相关章节。

单章和批量重审都会保留各章原有的结论绑定、不适用状态和原因，并重新校验所绑定的结论。只有整批检查通过才会保存。要改变绑定或适用状态，每次只指定一个章节。

- 重复传入 `--claim ID` 可追加本模块、本文件中已验证的结论。`--clear-claims` 清空原绑定，可在同一命令中用 `--claim ID` 指定新的绑定。
- 仅 `commands`、`collaboration`、`tests` 支持 `--not-applicable '原因'`。在正文说明原因，已有结论绑定时需同时传入 `--clear-claims`。不适用记录不能满足抽样交付。
- 恢复适用时，先写好并核实正文，再传入 `--applicable` 重新确认。需要绑定结论时可同时传入 `--claim ID`。

校验输出默认按模块和问题类别汇总；`--details` 展开全部诊断，`--json` 输出完整机器可读结果及字段路径。地图、能力和证据字段类型有误会定位到具体字段，不继续按错误结构读写。

零错误后复核所有警告，并人工确认行为描述、双方调用证据、路由/cron 的真实启用方式、配置默认值、命令前提与测试状态。自动检查不能证明源码与文字语义一致，也不验证任意 Markdown 章节锚点。交付时给出根/模块文档路径、范围、验证结果、未审阅和待运行环境确认的事项。

## 增量更新

**更新前检查模块地图顶层的 `guide_format`。** 先重跑 `analyze.py` 并核对扫描范围、文件归属和登记能力。只读检查旧正式文档时不改文件，未知版本停止处理。

- **无版本、`strict-v1` 或 `strict-v2`**。从正式地图生成 `strict-v3` 预览，按当前源码重写所有章节。生成器不复制旧正文、功能表、抽样声明或旧证据记录。能力和方面 ID、阅读与测试记录、交付模式保留，旧记录仍须核对时效。重新定位的结论均为 `unknown`。逐项核实源码后填写行为、路径和行号，更新结论状态，替换占位区块并重新捕获证据。若地图已声明完整审阅，先补齐所有必需结论再捕获。
- **已有旧预览**。保留原目录，从正式地图使用 `--new-preview --out-dir .agentsmd/drafts/next-review` 建立新会话。后续全部命令选用新目录的地图和证据。不得手改版本号、直接转正旧预览或用 `--write` 跳过重建。
- **已有 `strict-v3`**。重跑时保留本次预览的人工正文、证据及初次目标基线。已转正后开始下一轮更新时，从正式地图在新空目录建会话，核对保留的正文、结论及新增能力行。

按第 6 节校验后再显式转正。转正会整篇替换正式文档，先检查差异，确保仍适用的项目约定和人工指令已核实并写入新版。

重跑 `analyze.py` 后，对 `ast`、`index`、`context` 各自的新旧快照执行：

```bash
python3 <skill_dir>/scripts/diff.py --old <旧快照.json> --new <新快照.json> --root <项目根>
# --json 输出结构化符号、模块、结论和传递依赖影响
```

报告区分符号 body/contract/location/doc 等变化，重复 init/重载优先按内容和唯一契约匹配，避免声明顺序变化造成串配；无法唯一识别时报告歧义并退回文件级复核，不按顺序猜测。位置/注释/格式变化仍需更新引用；未索引的顶层语句、旧指纹缺失、增删/契约变化采用文件级保守复核。符号范围可以缩小证据复核集合，但不能据此跳过文件级审阅。

结合新旧 import 图的反向传递关系检查受影响模块，导入边不证明运行时影响。无法解析的外部 import、动态依赖和别名明确保留为限制。配置/CI/依赖/README 变化通过 context 快照补充。新增文件可能尚无引用，必须重新核对模块归属；扫描策略或工具版本变化时先重建可比基线。

审阅相关文字与源码后才更新模块地图、行号、统计并重新 capture；不要用盲目重捕获把过期说明“洗成通过”。重跑校验后保留当前基线。没有索引变化只表示已扫描信息相同。

## 写入边界

只新增/更新授权的 `AGENTS*.md` 和 `.agentsmd/` 分析产物。保留项目源码与人工维护指令；不自动提交、部署或修改项目配置。
