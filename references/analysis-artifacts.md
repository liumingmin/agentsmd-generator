# 分析产物与校验协议

本文用于审阅模块地图、登记证据、运行交付检查和解释增量报告。所有源码路径相对同一项目根；文档中的 Markdown 目标仍相对文档所在目录。

## 扫描范围与运行环境

`analyze.py --root <绝对路径>` 生成：

| 文件 | 内容 |
| --- | --- |
| `selection.json` | 全部候选资产路径、排除策略、是否应用 Git ignore、清单哈希 |
| `context.json` | 资产类别、部分 manifest 事实、文件哈希、诊断 |
| `ast.json` | Go AST、候选路由/任务；仅含 Go 时存在 |
| `index.json` | Python、JS/TS、其他支持语言索引及解析能力声明 |
| `module-candidates.json` | 可调整的分层模块候选，阅读/测试记录初始为空 |
| `modules.json` | 人工审阅的模块归属、文档、层级和阅读记录 |
| `evidence.json` | 绑定可见文案的结论、证据角色和源码指纹 |

整组结果写入不可变的 `snapshots/<snapshot_id>/`，每份报告带同一 snapshot_id，并保存 bundle 校验和。通过一次原子替换 `current.json` 发布；读取整组时固定一个版本，混合版本或校验和变化会报错。读取 selection、当前/上一代快照及 bundle 前检查结构；非法路径、字段类型或缺失校验和会报告错误，分析失败不替换既有结果。完整交付要求每份索引都有可重建的 scope（清单哈希、原始 options、有效 policy 和 Git ignore 状态）；完全缺少 scope 的旧索引仍可用于草稿检查，不能用于证明完整覆盖。写入锁防止两个发布者并发切换；锁随进程退出释放。源码或扫描清单在分析期间变化时，不发布新结果。

根目录的 `index.json` / `index.old.json` 等是配套工具可识别的逻辑引用文件，**不是报告正文**；所有配套读取工具同时兼容旧式真实 JSON。旧式报告在首次新发布时保留为上一版本，完整历史目录不自动删除。`modules.json` / `evidence.json` 始终独立维护，不随报告发布覆盖。

```bash
python3 <skill_dir>/scripts/snapshots.py list --dir <项目根>/.agentsmd
python3 <skill_dir>/scripts/snapshots.py show --dir <项目根>/.agentsmd --artifact index.json
python3 <skill_dir>/scripts/snapshots.py path --dir <项目根>/.agentsmd --artifact index.old.json
```

`show` 输出真实 JSON，`path` 输出可直接查看的不可变文件。不要用普通 json.load 解析逻辑引用。发布前被中断时保留上一整组；未发布版本可以留作诊断，不会自动当作当前结果。

`--out-dir` 可将分析结果放到项目外；此时其他命令需用 `--report` / `--ast` / `--map` / `--ledger` 等参数指定实际路径。项目内分析结果统一放 `.agentsmd`，防止将历史报告当作新输入。

Python 与 Go 分析只依赖各自标准库。JS/TS AST 额外需要 Node 和本地 TypeScript 编译器；显式传入 `--js-parser typescript --typescript /path/to/typescript.js` 可使环境缺失直接失败。默认 `auto` 的降级原因保存在 `notices`；文件中的 `parser`、`line_quality` 是实际能力来源，不按扩展名假定使用 AST。解析错误记入 `diagnostics`，不会伪装成成功或降级为“没有符号”。

可选 `.agentsmd/config.json`：

```json
{
  "exclude": ["third_party", "fixtures/large/**"],
  "respect_gitignore": true,
  "include_hidden": [".custom-source"]
}
```

默认保留 `.github` / `.circleci`，排除其他隐藏子目录；隐藏根目录本身可以作为项目根。排除项不含 `/` 时匹配任一目录/文件名，含 `/` 时按根相对路径匹配，可用 glob；这不是完整 gitignore 语法。Git 跟踪文件即使命中 `.gitignore` 仍参与扫描，显式排除始终优先。符号链接不跟随。单独运行 Python 工具可使用同样的 `--selection`、`--exclude`、`--no-gitignore`；Go 使用 `-selection`，未指定时为兼容的 legacy walk，范围不等同于统一扫描。

`scope.options` 单独保存本次显式选项，例如 `{"exclude":["fixtures"],"respect_gitignore":null}`；null 表示采用当前项目配置，false 表示显式 `--no-gitignore`。`scope.policy` 保存默认值、当前 config 和显式选项合并后的实际策略。verify、测试输入快照和转正前检查均用 options 加当前配置重新选择文件，不将旧 policy 重放为命令行排除项。因此删除配置排除规则、改变 respect_gitignore/include_hidden 后，即使旧清单中的文件内容未变，也会发现范围变化。显式命令行排除及 --no-gitignore 仍保留。分析发布前（包括 --selection 输入）同样检查当前范围。

旧 scope 缺少 options 时，无法区分哪些排除项来自配置、哪些来自命令行；重新 analyze 并核对 modules.scope 与归属后再验证，不自动猜测或静默放行。旧测试执行快照继续视作历史记录，需要实际重跑才可绑定新范围。

统计中的 `by_category` 互斥：test 优先，其次 generated，再次 production。`is_test` / `generated` 独立保留；源文件计数与资产 categories（可多选）的计数不同。生产代码优先展示热点；测试与生成代码分别展示。

## 模块地图

统一入口只生成候选。审阅职责和入口、修改文档名后，将候选保存成 `.agentsmd/modules.json`；后续新候选应与该地图对照，不能直接覆盖人工结果。

阅读中间状态的精简示例（不是完整交付示例；默认继续完成所有目标模块）：

```json
{
  "schema_version": 2,
  "delivery": {"mode":"draft","scope_confirmed":true},
  "root": "/absolute/project",
  "root_module": ".",
  "scope": {"复制当前分析的完整scope": "此处仅为格式说明"},
  "modules": [
    {
      "id": ".", "parent": null, "document": "AGENTS.md",
      "children": ["storage"], "files": [],
      "review": {"scope":"unreviewed", "reviewed_files":[], "exclusions":[], "capabilities":[], "entrypoint": [], "implementation": [], "test": {"status": "not_reviewed", "reason": ""}}
    },
    {
      "id": "storage", "parent": ".", "document": "AGENTS.storage.md",
      "children": [], "files": ["storage/store.py", "storage/test_store.py"],
      "review": {
        "scope":"sampled", "reviewed_files":["storage/store.py"],
        "exclusions":[], "capabilities":[],
        "entrypoint": ["storage/store.py"],
        "implementation": ["storage/store.py"],
        "test": {"status": "not_run", "reason": "已阅读断言，本次未执行"}
      }
    }
  ]
}
```

从工具生成的候选保留真实 `root` / `scope`；示例不能直接用作目标数据。每个源文件恰好一个所有者；纯概览模块可没有直接文件，但不能代替子模块阅读。父子关系必须双向，文档也需互链。默认候选文档名带短哈希避免目录转连字符后重名，可审阅后改为易读名称。

```bash
python3 <skill_dir>/scripts/modules.py plan --root <项目根> --map <新的候选.json>
python3 <skill_dir>/scripts/modules.py check --root <项目根> --no-docs
python3 <skill_dir>/scripts/modules.py check --root <项目根> --require-reviewed
```

`plan` 默认不覆盖已有文件；不要对人工地图随意使用 `--force`。`--no-docs` 只适合写作前检查唯一归属。检查中的源集合来自资产清单和语言索引的并集，因此识别为源码但未支持语法的 `.ps1` / `.rb` 等也不能悄悄漏掉。候选的 `index_coverage` 列出未获语法索引的文件，归属覆盖不代表解析覆盖。

`review.scope` 为 unreviewed / sampled / complete，独立于测试状态。默认交付目标是 complete。sampled 仅用于中间进度或用户明确要求的部分交付。审阅状态由生成器写入导航管理区，具体文件范围及排除理由维护在 `reviewed_files` 和 `exclusions`。业务字段“订单状态：未完成”、名为 `sampled` 的子模块链接及源码统计都不能代替审阅声明。完整交付要求如下。

- 完整和抽样交付都要求 `delivery.scope_confirmed=true`，用于记录助手已核对模块边界，无需用户另行批准。处于抽样交付中的 `review.scope=complete` 模块仍执行下列完整检查。有直属源码时，缺少入口、实现、测试处置或已确认的主要行为、接口或测试证据都会阻止交付。
- 地图声明 `delivery.mode=complete` 时，有直属源码的模块须声明 `review.scope=complete`。无直属源码的根节点和父节点可以省略范围或保留 `unreviewed`。任何节点显式声明 `sampled` 都会阻止完整交付。`draft.py --write` 刷新正式导航前同样检查范围。普通预览仍允许生成，便于继续审阅和修正记录。
- 每个归属文件恰好出现在 reviewed_files，或出现在 exclusions（对象含 path / reason）；入口与核心实现必须实际阅读，不能排除。
- 逐个核对 `review.entrypoint` 的文件。在主要能力的主结论或 covered 方面，用 `entrypoint`、`implementation`、`callee`、`interface` 或 `test` 角色的已确认源码证据建立关联。仅有 `caller` 或 `configuration` 引用时，完整检查会报告仍需交代该入口。多个入口可对应同一能力。若某入口仅辅助装配或转发，可在 review 下记录 `"supporting_entrypoints": {"src/bootstrap.py": "只把请求转发给已说明的订单处理器"}`。该字段可省略；键须为已登记入口，值须说明具体职责。
- 每项主要能力有唯一 id、title、status=reviewed、主要 claims，并交代 input / success / failure / configuration 四方面。
- covered 方面引用匹配的已确认 claim。not_applicable 填写原因。pending/unknown 不能作为完整交付。可执行能力至少有 covered 的成功结果。

所有交付模式都要求结论 ID 匹配 `[A-Za-z0-9_.:-]+`。整张地图的 `aspects.<方面>.claims` 中不得重复登记同一个 ID，包括同一数组内、跨方面、跨能力和跨模块的重复。即使方面仍为 `pending`，也要检查显式 ID 和下一轮预览将生成的默认 ID 是否冲突。`not_applicable` 不生成默认 ID。证据清单中每个 ID 只能有一条记录。主结论可引用对应方面的 ID，所以下例的 `save-success` 同时出现在主结论和 success 方面。

能力清单片段：

```json
{
  "id":"save", "title":"保存记录", "status":"reviewed", "claims":["save-success"],
  "aspects":{
    "input":{"status":"covered","claims":["save-input"]},
    "success":{"status":"covered","claims":["save-success"]},
    "failure":{"status":"covered","claims":["save-failure"]},
    "configuration":{"status":"not_applicable","reason":"该入口无可变配置；已核对实现及依赖注入位置"}
  }
}
```

每条 confirmed claim 在自己的区块内写清已确认的事实并附可见证据。完整和抽样交付均按每个源码文件的实际归属核对阅读记录。跨模块的调用方、被调用方、接口和测试文件同样须由各自的归属模块列入 `reviewed_files`，且不在 `exclusions`。普通配置文件无需登记源码归属。可用正文或有说明的表格数据行。每条对应 claim 登记相同 module / capability（如 save）及单一 aspect。用不同结论解释校验、成功结果和错误分支，不能用一条成功说明同时填充失败方面。configuration 方面的 confirmed claim 使用 configuration kind，分别提供来源与读取实现的证据。纯接口/测试模块仍能使用 interface/test，不强制虚构运行流程。

`verify.py --require-reviewed` 等同于 `--delivery complete`；省略模式时沿用地图的 delivery.mode，没有地图/声明时才按 draft 检查。地图声明 complete 时不会被较弱的 CLI 参数降级；显式模式与地图不符会报错。用户要求的抽样交付使用 --delivery sampled，中间草稿在地图如实记录 draft。已有正式地图可继续只读检查。更新旧文档时在预览中按当前源码重建，完整交付前补齐上述字段。能力清单及阅读记录是审阅者声明，机器不能证明不存在尚未登记的业务功能。

阅读记录另含 `review.source_hashes`（根相对路径 → SHA-256）及 `recorded_at`。哈希覆盖模块所有直接归属源码，包括已读和排除的文件。即使只在证据片段以外新增函数，模块的阅读快照也会过期。

移走最后一个直属文件后，`files` 为空，旧快照中的路径仍会触发归属变更错误。核对转移后的职责，清理原模块中已失效的文件处置、入口、实现和能力记录。复核后为原模块运行 `record-review`，将快照更新为空集合，再确认受影响的章节。新归属模块也须按实际阅读情况更新。原本就没有直属源码且没有旧快照的概览节点无需额外操作。

`strict-v3` 抽样交付中，有直属源码的模块只要声明了 `sampled` 或 `complete`、已有非 `pending` 章节记录，或本模块当前文档有经证据校验的 `confirmed` 结论，就须通过阅读快照检查。即使所有章节仍为 `pending`，将范围改回 `unreviewed` 也不能跳过已有结论对应模块的检查。先复核源码，再如实声明阅读范围并运行 `record-review`。

```bash
# 先阅读并更新能力清单/文案，再显式冻结已复核模块；可重复 --module
python3 <skill_dir>/scripts/modules.py record-review --root <项目根> --module storage
```

命令要求已声明 sampled/complete 且源码索引新鲜，只更新指定模块的源码哈希和记录时间，不提升阅读范围、不确认能力、不运行或改写测试结果，也不重捕获证据。旧地图可继续做草稿检查；缺失哈希时报告未冻结阅读，不能作为完整交付。source_hashes 内容变化或文件归属集合改变时，重新分析/capture 不会自动消除 stale，必须实际复核后再 record-review。文件排除理由仍需人工判断是否合理。

`review.test.status` 允许 `not_reviewed`、`not_run`、`not_found`、`not_applicable`、`passed`、`failed`。除未审阅外均需 `reason`，未发现时写搜索范围。通过/失败必须额外记录真实的执行信息和输入快照，推荐由显式执行工具生成：

```bash
# 仅在确实需要运行且命令已获授权时执行；脚本不猜测命令、不启动隐含测试
python3 <skill_dir>/scripts/teststate.py --root <项目根> --module storage --cwd . -- python3 -m unittest discover -s tests
# 共用一条测试命令覆盖多个已核对模块时，可重复 --module
```

工具要求索引新鲜，按参数数组执行（无隐式 shell），保存 command、argv、项目相对 cwd、UTC timestamp、真实 exit_code，并将执行前的 selection scope 和 source_hashes 写入 execution。快照保守覆盖扫描范围内的全部资产，包括源码、测试、配置、依赖/锁文件，另绑定 `.agentsmd/config.json`；不包含 AGENTS 文档或其他分析产物。执行后再次比较输入，输入变化则 inputs_unchanged=false，结果不能算当前版本已验证。失败命令同样保存记录，CLI 返回失败；不提升 review.scope、能力或结论确认状态。运行期间地图被修改则不覆盖该地图。

缺少输入指纹的旧记录，或源码、测试、配置、文件集合/扫描策略变化后的结果，只能视为历史结果。完整检查拒绝将其作为当前 passed/failed，草稿检查给出警告；record-review、重新分析、capture 均不刷新测试指纹。应实际重新执行，或将当前状态如实设为 not_run 并在 reason 中交代历史结果和未运行原因。环境、外部服务和未扫描的安装依赖不在此快照保证内；没有测量覆盖率则不提供覆盖率结论。校验器不会运行测试或独立证明手填执行记录真实，也不为生成文档强制执行有外部副作用的集成测试。

## 结论与证据

可见文案用唯一 ID 绑定。将起止标记放在代码围栏外，避免重复或嵌套。同一行的多个 `agentsmd:` 注释会逐一识别，未登记的 claim 和遗留的占位标记都会阻止完整交付。代码示例、HTML 属性和链接标题中的标记不参与配对。

```markdown
<!-- agentsmd:claim storage-save -->
保存入口校验标识后调用持久化接口；存储失败向调用方返回错误。
证据：[api/save.py:L12-L20](api/save.py#L12-L20)、[storage/store.py:L5-L16](storage/store.py#L5-L16)。
<!-- agentsmd:endclaim -->
```

草稿证据示例（行号应替换成真实源码范围）：

```json
{"claims":[{
  "id":"storage-save", "module":"storage", "document":"AGENTS.storage.md",
  "kind":"flow", "status":"confirmed", "capability":"save", "aspect":"success",
  "evidence":[
    {"role":"caller","path":"api/save.py","line":12,"end_line":20},
    {"role":"callee","path":"storage/store.py","line":5,"end_line":16,"symbol_id":"func:save#0"}
  ]
}]}
```

每个区块的可见源码链接与 evidence 的路径、起止行集合必须一致，并包含匹配的行号锚点。多处角色可以共用同一范围。全文中的本地源码证据都要写成 `[src/save.go:L8](src/save.go#L8)` 这样的可点击引用。仅写 `[错误分支](src/save.go)`、只给目标加行号或漏写锚点都会报错。区块外的整文件导航可用文件名或项目根相对路径作标签，目标不带锚点。目录、外部 URL 和图片不按源码证据检查。

`symbol_id` 可选，来自索引；范围必须在对应符号内部。正则符号没有语法指纹时使用源码范围，不伪造符号哈希。`end_line` 缺省等于 `line`。确认后的证据可跨模块，但 behavior/flow 必须包含本模块拥有的 implementation/callee。

| kind | confirmed 需要的 role |
| --- | --- |
| behavior | implementation |
| flow | caller + callee |
| configuration | configuration + implementation |
| interface | interface |
| test | test（定位具体断言，执行状态另外记录） |

还可用 entrypoint 角色补充入口证据。每条主要能力分别记录，不用一条泛泛结论代表所有功能。纯声明模块可用拥有本模块接口证据的 interface 结论；纯测试模块可用本模块 test 证据满足主要结论要求，不必编造运行流程。`inferred` / `unknown` 必须有 `reason`，文案中也需出现“推断”/“待核实”（或相应英文）。写作时向读者明示不确定性。脚本使用结构化状态，不扫描这些词语。

```bash
python3 <skill_dir>/scripts/evidence.py capture --root <项目根> --draft <草稿.json> --confirm-claim storage-save
python3 <skill_dir>/scripts/evidence.py check --root <项目根> --require-modules
python3 <skill_dir>/scripts/verify.py --root <项目根> --require-reviewed
```

`capture` 将结果写入 `--ledger`，缺省使用所选地图的配套清单。若未传入 `--draft`，它还会从该清单读取输入。单独提供的草稿可以省略 `root`。已声明的项目根目录、每条结论的模块和文档路径须与本次项目及地图一致。已有输出清单也会独立校验。允许另存匹配的自定义副本，禁止覆盖其他项目或其他会话的配套清单。预览地图不能写正式清单，正式地图也不能写预览清单。

捕获证据要求地图为 `strict-v3`，另存自定义副本时也适用。写入正式清单或预览配套清单前，脚本核对同目录的 `modules.json` 或 `modules.draft.json`，并在批次锁内复查地图。可传入 JSON 内容相同的地图副本。若副本含有独立修改，可用 `--draft` 指定输入证据，并用 `--ledger` 指定新的输出文件。遇到旧地图，使用 `check` 查看现有证据，从正式地图生成新版预览后再捕获。

并发捕获同一自定义副本时，写入者通过目标旁的 `.<文件名>.capture.lock` 互斥，并在锁内复查目标内容。替换已有副本时继承其文件权限位。遇到冲突后，重新读取副本、合并改动，再运行捕获。

捕获时记录所选地图、显式输入草稿、读取的 Markdown 文档和证据文件的内容指纹。配套清单与自定义副本都在暂存后、替换前复查这些输入。文件变化或消失时停止写入，保留原清单和并发编辑。

`capture` 读取实际 Markdown 区块，记录 statement/hash、file_hash、snippet_hash 和可选 symbol_hash。所有检查通过后才写入。后续检查捕获文案改动、范围越界、过期片段、失效符号、缺失角色和不完整导航。v3 的已确认结论还核对整个证据文件的指纹。文件变化后先复核引用，再显式确认受影响的结论。标记覆盖率只针对已登记结论，未标记自由文本和结论是否由证据逻辑推出仍需人工审查。

`verify.py` 自动发现模块地图/证据清单，也可用 `--modules` / `--evidence` 指定。显式统计按来源校验，例如：

```html
<!-- agentsmd:stats {"source":".agentsmd/ast.json","file_count":12,"package_count":3,"symbol_count":48} -->
```

可额外加入与报告一致的 `by_category` 对象。存在模块地图时，只检查地图声明的交付文档；仓库其他模板和指令文件不强制适用导览章节。仍需保留和遵守这些原有指令。

## 文档与证据框架

```bash
python3 <skill_dir>/scripts/draft.py --root <项目根> --map <已审阅地图.json>
```

默认预览位于 `.agentsmd/drafts/`，同时生成配套 modules.draft.json / evidence.draft.json。预览地图的 document 指向预览文件，final_document 保存最终目标，final_document_hash 保存初次预览时目标的 SHA-256（null 表示尚不存在）；preview.directory 及 preview.artifact_hashes 记录预览位置与最终 modules.json/evidence.json 的基线。重跑预览保留这些基线及人工内容，不用刷新哈希掩盖目标冲突。所有本地链接按实际文档目录计算。

再次运行默认生成命令时会读取该目录中已保存的预览地图和证据清单，继续同版本会话。即使默认输入仍是正式地图，也保留预览中的阅读、能力、测试记录与证据，以及初次预览的目标基线。输入的模块 ID、最终路径、父子关系、归属和扫描范围需与会话相容。显式传入预览地图时，其内容须与当前会话的 `modules.draft.json` 一致。请先在会话中保存审阅修改。未指定 `--out-dir` 时采用预览地图记录的目录。

首次建图可使用候选地图。若项目已有 `.agentsmd/modules.json`，新建预览时沿用 `strict-v3` 正文以及使用 `--write` 刷新正式导航都要求所选地图与正式地图一致。正式地图仍为旧版时，请从该地图重建预览，不能使用新版副本跳过重建。

会话建立后，即使正式证据文件损坏，也可继续编辑和校验预览。转正时仍按初次预览保存的基线检测正式文件冲突。

生成 `strict-v3` 预览时，显式指定的 `--ledger` 必须存在且 `root` 指向当前项目。每条结论的 `module` 和 `document` 必须对应输入地图的同一节点。从正式地图首次生成或使用 `--new-preview` 时，先核对正式路径，再转换为预览路径。继续已有会话时，只有 `--map` 指向预览地图，才能用 `--ledger` 指定已核对的副本。可新增结论，但不能删除已有 ID 或将其转给另一模块。

生成、捕获、章节确认、校验和转正统一要求预览文档路径精确等于 `preview.directory` 拼接 `final_document`。例如会话目录为 `.agentsmd/drafts`，正式路径为 `docs/AGENTS.md` 时，只接受 `.agentsmd/drafts/docs/AGENTS.md`。即使另一会话也在该目录下，`.agentsmd/drafts/other/docs/AGENTS.md` 仍会被拒绝。检查失败时保留预览和正式文件。

首次生成预览和 `--new-preview` 都会在批次锁内确认目标地图、证据清单和导览文件仍未创建。另一进程已建立会话时，后写入者会收到冲突提示。此时可用已生成的预览地图继续审阅。

需要建立新基线时，从最终地图在未占用的目录创建新会话：

```bash
python3 <skill_dir>/scripts/draft.py --root <项目根> --new-preview --out-dir .agentsmd/drafts/next-review
```

新会话只在正式地图为 `strict-v3` 时沿用正式正文。旧版一律重新生成。目录已有文件时拒绝重置；已有正文但会话地图/ledger 缺失、损坏或不兼容时也不自动补建新基线，先保留并合并旧内容，或换用新空目录。恢复操作留下的空子目录不影响重新生成。生成期间会话元数据或正文发生并发修改时停止，不覆盖该编辑。

框架包含导航、仅直接归属的分类统计、源码行号候选及待核实文本，不把函数名改写成功能保证；所有新增证据为 unknown。候选先做词法分隔：Python 使用 tokenize；常见 C 风格语言排除行/块注释、引号字符串和原始字符串。JS/TS 必须具有 TypeScript AST 保存的 candidate_exclusions 与有效语法标记，按 UTF-16 偏移排除注释、字符串、正则字面量、整个模板及 JSX element/fragment/self-closing expression，不依赖斜杠上下文猜测正则。模板插值、JSX 文本、属性和内部处理器整体保守跳过；同一函数中这些表达式外的实际分支仍可给出候选。中文及非 BMP 字符不会改变行号定位。JS/TS 仅正则降级、旧索引缺少上述范围或语法无效时不提供自动候选，需重建 AST 或人工定位。

字面量保留为无语义的表达式占位，维持行号，因此真实的 `return "ok"` 或返回 JSX 仍可提供返回位置，但字面量中的 `throw`/`raise` 不提供失败位置。不支持的语言、未闭合注释/字符串或过期源码不提供自动候选。随后在归属的非测试、非生成实现中按 input/success/failure/configuration 分别匹配校验、返回/副作用、错误分支和配置读取信号，再按能力名称及已登记实现排序，最多给出三个位置。匹配不是语义证明。未匹配的方面保留空证据并说明需人工定位，不回退到首文件/首符号；首次建档且尚无旧文档或证据清单时，手工指定的方面证据保留为待核实候选。同版本续写也保留这些提示。

默认完整交付的预览转正流程（路径均替换为实际绝对路径）：

```bash
# 完成全部目标模块的阅读与正文；阅读/测试记录命令也用 --map 指向这份预览地图
# 修改最终地图不会更新已保存的预览；完成后在预览地图声明 complete，并刷新生成状态
python3 <skill_dir>/scripts/draft.py --root <项目根> --map <项目根>/.agentsmd/drafts/modules.draft.json
python3 <skill_dir>/scripts/evidence.py capture --root <项目根> --map <项目根>/.agentsmd/drafts/modules.draft.json --ledger <项目根>/.agentsmd/drafts/evidence.draft.json --confirm-claim storage-save
# 示例使用没有直属源码的根概览和一个 storage 模块，按实际情况替换 ID 和章节
python3 <skill_dir>/scripts/review.py confirm-section --root <项目根> --map <项目根>/.agentsmd/drafts/modules.draft.json --module . --section purpose --section architecture --section commands
python3 <skill_dir>/scripts/review.py confirm-section --root <项目根> --map <项目根>/.agentsmd/drafts/modules.draft.json --module storage --section responsibility --section behavior --section collaboration --section tests
python3 <skill_dir>/scripts/verify.py --root <项目根> --modules <项目根>/.agentsmd/drafts/modules.draft.json --evidence <项目根>/.agentsmd/drafts/evidence.draft.json --delivery complete
python3 <skill_dir>/scripts/draft.py --root <项目根> --promote
python3 <skill_dir>/scripts/verify.py --root <项目根> --delivery complete
# 按需加 --strict
```

`--promote` 默认按 `complete` 检查预览地图和证据清单。任何节点声明抽样审阅、有直属源码的模块未完成阅读、主要能力或方面未完成、证据未确认或正文未完善时，均拒绝写入最终目标。用户明确要求部分交付时，地图须为 delivery.mode=sampled，且转正命令显式加 --delivery sampled，前后校验使用相同模式；模式不一致会报错，不自动提升或降级。该参数仅适用于 --promote。自定义预览位置用 --map 指定；未显式传入 --ledger 时，转正、evidence capture/check 和 verify 会从所选预览地图的 preview.directory 选择配套 evidence.draft.json，不回退到正式或默认预览证据。显式 ledger 与地图不匹配仍报错。要求已核对模块边界、当前扫描范围和索引新鲜、预览 claim 与捕获记录一致。先检验原证据及整篇预览的链接、源码行号、解析配置、索引新鲜度和显式统计，再在内存中重定位链接并校验全部目标正文；新文档之间的链接按本次写入批次检查。通过后才将人工预览正文写到 final_document，重定位父子导航、跨文档链接和源码链接，保留围栏中的示例。只更新路径重写导致的 statement/statement_hash，不重新 capture 源码指纹，不改变 review、测试记录、claim.status 或 delivery.mode。显式抽样转正不会使草稿成为完整审阅；完整模式检查阅读/能力/证据记录，不能代替审阅者实际阅读源码。

转正时先在内存中准备所有正式文档、`modules.json` 和 `evidence.json`。引用这些目标时，行号检查和证据哈希计算使用本次拟写入的原始字节，包括换行符。其他文件仍从磁盘读取。行号越界或已确认的证据哈希过期时，整批停止，不自动刷新证据。

Markdown 链接按结构读取和定位，只替换本地目标的路径部分。保留查询参数和锚点的原始写法，包括转义符和字符实体。显示标签、可选标题、引用 ID、围栏/行内/缩进代码、转义示例及注释保持原样。支持普通链接、图片链接、完整/折叠/快捷引用式链接、尖括号目标、平衡括号及嵌套图片链接。引用定义中被使用的目标迁移一次。`content` 和 `claim` 区块内生效的定义即使暂时没有引用也随文档迁移。区块外未使用的定义、同名的后续重复定义、外部 URL 和纯锚点保持原样。

捕获、校验和转正共用 Markdown 解析得到的 claim 区块，将换行统一为 LF，再保存 `statement` 并计算 `statement_hash`。`agentsmd:` 后的空格或制表符不影响标记识别。所有实际区块都要有合法、唯一的 ID，并在对应文档的 ledger 登记。区块内的缩进代码、围栏代码和 `<pre>` 示例都参与哈希计算。示例中的 claim 标记只作示例，不能切分结论。若旧记录遗漏了这些内容，先核对原文，再重新捕获。正式文档保留预览文件的原始换行，源码指纹仍按原始字节计算。

转正时先按精确路径查找批次内的文档和 JSON 文件。对已有文件，只有文件系统确认两个路径指向同一文件时才识别别名。指向预览文档的别名随文档迁移，指向正式目标的证据和行号按拟写入字节检查。尚未创建的目标须使用精确路径。证据标签、链接路径与 ledger 路径仍须一致。

### 功能清单格式与版本更新

- 新建预览时，地图顶层写入 `"guide_format": "strict-v3"`，转正时随地图保存。无版本、`strict-v1` 或 `strict-v2` 正式地图仍可只读检查。其他未知版本报错。CLI 的 `--strict` 只控制警告是否导致失败。
- 重建前运行 `analyze.py` 并核对模块归属。生成器检查当前扫描范围与文件指纹，沿用模块关系、能力登记、阅读记录、测试记录和交付模式。旧正文、额外手写段落、审阅声明及旧证据清单不进入新版预览。按登记能力和方面 ID 从当前实现重新生成 `unknown` 候选，跳过 `not_applicable` 方面。旧的方面证据提示不会沿用。重建不会刷新阅读和测试指纹。
- 旧版预览不能续写或转正。保留原目录，使用正式地图和 `--new-preview --out-dir .agentsmd/drafts/next-review` 新建。后续刷新、登记、捕获、验证和转正均指定新目录下的地图。旧正式文件仅在显式转正且校验通过后替换。
- 同版本续写保留已有正文、证据、表格和原始目标基线，新增能力只补行。转正前核对项目约定和手写指令，按源码补齐所有章节、行为与证据，清除占位区块。已登记 complete 的模块须先确认必需结论再捕获。
- 有直接源码或有能力登记的模块在 `behavior` 正文区块内放置一张 Markdown 表格，使用固定表头 `能力 ID | 功能名称 | 行为说明 | 源码证据`。表格位于列表、引用和 claim 之外。每个登记 ID 恰好出现一次，按原大小写填写，可包在行内代码中。名称只供展示。仅行为列提供说明，其他章节、依赖、链接、签名及统计不能替代该列。
- 行为写清触发、处理、结果及失败条件，进度和未审范围记入地图。脚本检查单元格结构和非空情况。是否仅写了进度、签名、导航或业务说明不足，由实际阅读源码的审阅者判断。
- 地图中每项能力的 `id` 都必须匹配 `[A-Za-z0-9_.:-]+`。草稿、抽样和完整模式均检查模块内唯一性，区分大小写。不同模块可使用相同 ID。
- 源码证据列只接受带路径和行号的可见 Markdown 链接，允许用空格、顿号、逗号或分号分隔。每条链接都要匹配本模块该能力已登记的 confirmed claim 中的一个文件和行范围。claim 区块仍须列全其自身证据。完整交付、抽样交付和已声明完整审阅的模块中，每条已确认结论须在相应能力的唯一 covered 方面登记，且与 ledger 的 `module`、`capability`、`aspect` 一致。能力的主结论也不能引用其他能力已确认的结论。预览、重定位后的正文和最终文档共用检查逻辑。
- 完整交付和抽样交付都必须提供所选地图的配套 ledger。主结论和 covered 方面引用的每个 ID 都要有对应记录，核对其 `module`、`capability` 和已登记的 `aspect`。抽样交付仍使用相同表头和登记 ID，未完成模块可保留归属一致的 unknown 或 inferred 记录，留空未确认的行为或证据。已填写的证据仍按登记范围逐条核对。
- 抽样交付的主结论可以使用已登记的 `pending` 方面及其显式或默认 ID。移除该方面、换用其他 ID 或改为 `not_applicable` 后，须同步调整主结论和证据清单。仅为将来预留的 pending ID 可暂时没有证据记录。
### 显式确认与过期判定

`strict-v3` 按解析出的管理标记识别正文，标题可自定义。表格与普通说明使用同一种章节边界。content、pending、claim 和导航区块相互独立，不能交叉、嵌套或复用章节 ID。content 和 pending 的标记各自独占一行，放在列表、表格和引用外。代码示例中的注释不作管理标记。

```markdown
## 模块职责

<!-- agentsmd:content responsibility -->
保存入口检查记录标识，再把合法请求传给存储接口。
<!-- agentsmd:endcontent -->

<!-- agentsmd:pending -->
待核实
- 超时后是否重试
- 如何处理重复请求
<!-- agentsmd:endpending -->
```

`review.sections` 以章节 ID 为键。生成时每项为 `{"status":"pending"}`。替换整个内部占位区块后，用 `review.py confirm-section` 指定一个模块和一个或多个 `--section`。只有显式确认写入 `status`、`content_hash`、`review_hash` 和 `claims`。同次选择的章节全部满足要求才更新地图，预览默认使用 `.agentsmd/drafts/modules.draft.json`，其他会话显式提供 `--map`。

| 审阅对象 | 交付要求 |
|---|---|
| 根文档 | 确认 purpose、architecture、commands。有直接源码或登记能力时还要确认 behavior |
| 其他模块及父级概览 | 确认 responsibility、behavior、collaboration、tests |
| 不适用章节 | 仅 commands、collaboration、tests 可用。说明具体原因，单独确认该章节时加 `--not-applicable '原因'` |
| 仅部分交付的文档 | 至少一项已确认章节、已确认的功能表或验证通过的本文件本模块 confirmed 结论。声明完整审阅的模块仍按完整要求检查 |
| 功能表 | 按整张表确认。抽样交付可留空未核实的行为和证据格，空表不能确认 |
| 其他文字 | pending、未登记的自由正文、自动导航、未确认章节、unknown 和 inferred 均无交付资格 |

章节、行为说明和 confirmed 结论共用正文检查。解析器提取段落和表格数据单元格中的可见文字，排除标题、表头、列表与任务标记、引用前缀、表格分隔符、图片和 Markdown 链接。剩余内容至少要有一个 Unicode 字母或数字，汉字也计入。仅用列表列出证据链接无法确认结论。引用检查另行覆盖可见标题和表头，忽略行内代码和代码块中的引用示例。

新确认或修改的结论需要在配套 ledger 中明确设置 `status=confirmed`，再在同一次 `evidence.py capture` 为每项重复传入 `--confirm-claim ID`。移除草稿提示并填写真实、可见的结论与证据。确认指纹绑定结论正文、实际链接目标、模块、能力、方面、类型、状态和证据。普通 capture 不产生或刷新确认，草稿生成和 record-review 也不会确认章节。

单章和批量重审都会逐章保留已有的绑定、适用状态和原因，并重新校验所有保留的结论。确认记录还绑定模块和章节 ID、已绑定结论的确认指纹及模块源码快照。根文档的 `commands` 和其他模块的 `tests` 同时绑定各自模块的 `review.test`。测试结果、执行命令或输入快照变化后，需要复核并重新确认对应章节。任一章节或依赖检查失败，整批记录保持原样。

以下参数仅用于单章确认。

| 操作 | 参数 |
|---|---|
| 追加本地已验证结论 | `--claim ID`，每个新 ID 传一次，已绑定的 ID 不会重复添加 |
| 清空绑定 | `--clear-claims` |
| 替换绑定 | `--clear-claims --claim ID`，可重复传入 `--claim` |
| 设为不适用或更新原因 | `--not-applicable '原因'`，原有绑定须用 `--clear-claims` 明确解除，不能同时添加结论 |
| 恢复适用并确认正文 | `--applicable`，可同时添加结论 |

章节和结论指纹同时记录原文、可见内容及实际链接目标。修改外层 HTML 使部分正文隐藏时，即使区块原文未改，也要重新确认。换行统一为 LF。引用式链接和图片还绑定区块内的使用位置、标签和类型。例如正文为 `[部署] 与 [回滚]` 时，把区块外的定义从 `[部署]` 改到 `[回滚]`，即使地址不变也需重新确认。定义和使用位置分别跟踪，删除待核实区中的最后一处引用不会使定义所在章节过期。指纹计算和迁移均解析项目内符号链接，保留查询参数和锚点。指向同一项目内最终目标的路径调整不会使确认过期，改指其他文件需要复核，越出项目根目录的链接会被拒绝。

旧版 `strict-v3` 确认指纹若未记录可见内容或引用式链接的使用位置，或根文档的 `commands` 尚未绑定已有的测试记录，升级后需复核并重新确认受影响的记录。保留已有正文和证据，先确认结论，再确认受影响的章节。校验器不自动改写 JSON。

`modules.py check`、`verify.py` 与转正前后执行相同的结构和确认校验。仅修改记录状态、补充未登记正文或移动标题不能补足未确认的章节。审阅者负责文字含义与证据充分性。指纹用于发现变更，不能证明审阅动作真实发生。

### 模块归属与能力要求

- 严格模式转正前，每项已登记能力都要有非空 `title`，包括抽样交付中尚待核实的能力。读取缺少标题的旧地图生成预览时，脚本可暂用能力 ID 标注待核实结论。须在预览地图补齐标题，表格的功能名称无法代替地图字段。
- 无直接源码的根模块或父模块也须为已确认结论登记能力。完整交付时同样检查能力状态和四个方面。文件阅读记录由源码归属模块提供。无直接源码、无能力登记且无已确认结论的概览节点只需原有章节和导航。
- 功能表和 claim 分别位于独立区块中。任何 Markdown 表格的表头和数据单元格都不能包含生效的 `claim` 或 `endclaim` 标记。claim 可包含完整的补充表格。区块内的标题、补充表格和示例不会声明章节，也不改变章节归属。
- 旧版正式文档只读兼容原格式。更新时不从旧版紧凑表格、正文或证据推断新确认。

### Markdown 可见性与引用

- 导航、verify、证据检查与 diff 按整篇文档识别链接。定义可在 claim 外，也可位于列表或引用块内。定义必须从块首开始，紧接正文时先留空行，在引用块内可用单独一行 `>` 分隔。目标或标题另起一行时，省略列表缩进或引用前缀仍可能延续定义。若下一行引号内的文字应当作为正文，先留空行。即使 claim 正文哈希不变，引用校验也会检查定义的目标和行号。
- 引用定义的跨行标题必须在下一张表格前闭合。表格按原文划分单元格，行内代码、链接和标题只能在各自的单元格内配对。未闭合的 `<pre>` 示例止于当前 Markdown 单元格末尾。同一格内的 `</pre>` 不会结束外层隐藏元素，其内的链接不能作为证据。后续单元格和表格后的可见链接照常校验和迁移。表格后的独立引用块另行解析。图片替代文本里的 HTML 不会隐藏图片后的正文，源码证据应单独写成可点击的文字链接。
- 普通段落中的行内 `<span hidden>` 会隐藏同段后续内容，包括软换行后的文字，作用范围止于 `</span>`、段落末尾或单元格末尾。紧凑列表项的直属正文没有段落标签，`<span hidden>` 或 `<ins hidden>` 可跨子标题、引用块和嵌套列表，直至显式闭合或所属列表项结束。同级项或同项直接子块由空行分隔时，整个同级列表按宽松列表处理，这些行内元素随段落结束。空列表项与同一列表的下一项之间的空行也计入判断。
- 浏览器可在后续段落、同级列表项和引用块外重建未闭合的 `<strong hidden>`、`<em hidden>` 等格式标签。显式闭合各层标签后再写证据。单元格内开启的格式标签不延续到下一单元格。证据、状态、链接校验和迁移均按同一可见范围处理。
- `<span hidden />` 中的斜杠不能关闭元素。独立 HTML 块或 `<div hidden>` 可以跨段落。段落中的 `<span hidden>` 结束后，后续尚未闭合的隐藏块仍然生效。标题内打开的普通隐藏元素随标题结束。块级注释和原始 HTML 结束后，同一行的 HTML 标签仍会影响后续内容的可见性。`<iframe>`、`<textarea>`、`<script>`、`<style>` 和 `<title>` 会持续到真正的结束标签，期间的 Markdown 链接不可点击。展示标签写法时使用行内代码或代码块。
- 新段落会结束前一个 `<p hidden>`。引用块或列表项中打开的 `<div hidden>` 不会隐藏容器外的正文。多行 HTML 标签在引用块内续写时，每行开头的 `>` 属于引用前缀。属性中的示例标记不参与 claim 配对。隐藏表格中的单元格和表题不能提供证据，直接放在表格行或表格下的普通段落可能被浏览器移到表格外。省略 `</td>` 或 `</th>` 时，后续同级单元格、行或表格结束标签会结束当前单元格。表格后另起段落的可见链接仍须校验和迁移。
- 引用 ID 匹配时忽略大小写、首尾空白和连续空白的差异，保留实体和反斜线转义。例如 `a&amp;b` 与 `a&b` 属于两个 ID。折叠引用用 `[说明][]`，写成 `[说明][ ]` 或在空括号内换行均无效。表格单元格会先还原转义的竖线，表内 `[说明][a\|b]` 对应表外定义 `[a|b]: ...`。ID 内的方括号需要转义，例如 `[src\[run\]]`。相同 ID 采用全文中首个有效定义。即使定义位于隐藏元素内，以空行分隔的 Markdown 定义也可能决定外部可见链接的目标。
- 行内链接的标签、目标和可选标题须在同一段落内。标题里含有 `run()` 时可用双引号包住整个标题。使用圆括号包住标题时，内部圆括号须转义。跨行时避免新开列表项、引用块或标题。在引用块内可用 `>` 续行。普通链接嵌套时，内层链接生效。建议把多个链接并列书写。
- 自动链接、CDATA、处理指令及原始 HTML 块内未渲染为链接的 Markdown，或 HTML 属性和 `hidden` 元素中的内容，均不能作为源码证据或功能入口。空行不会结束 HTML 注释或 `<textarea>` 等元素的字面内容。Markdown 代码示例中的 `-->` 和 `</textarea>` 也不会关闭前文的注释或元素。引用定义后独占一行的 `<span>` 等标签也可以开启 HTML 块。普通行内元素可包裹可见链接。转义的标签、链接标题及已解析引用 ID 中的 HTML 示例按字面文本保留。块级注释占用结束符所在的整行，行内代码的反引号仅在本段内配对。
- 在列表和引用块中，缩进相对于当前层级计算。紧接普通段落新开有序列表时从 `1.` 开始，其他起始编号先留空行。只有列表标记的空项遇到空行即结束，随后相对上层缩进四格的内容属于代码示例。有正文的列表项可以在空行后缩进续写。分隔线和标题后的缩进代码保持原样。
- 章标题可用井号（ATX）或下划线（Setext）。`===` 和 `---` 分别对应一级和二级标题，标题前与上段留空行。两种写法共用重复标题编号。锚点按渲染后的标题计算，`__run__ 入口` 对应 `#run-入口`，“`run`入口”对应 `#run入口`。行内代码中的下划线保留。链接指向的章节到下一个同级或更高级标题为止。标题本身不计入行为说明，标题中的链接仍需校验和迁移。

转正时，所选地图和证据清单须与 `preview.directory` 下的 `modules.draft.json`、`evidence.draft.json` 分别一致。允许 JSON 排版、对象键顺序不同的副本。若要恢复已撤回的确认，先在当前会话重新核实和确认。脚本在批次锁内复查配套文件、预览正文及实际读取的源码和配置指纹，并再次检查扫描范围，覆盖暂存期间新增或移除的文件。

最终文档及 `.agentsmd/modules.json`、`.agentsmd/evidence.json` 共用恢复批次。目标与初次预览基线不同且不等于本次输出时，在首次写入前报冲突；需先人工合并目标与预览，不能只改哈希跳过检查。预览在转正校验/暂存期间被编辑也会停止。完全相同的重复转正安全。旧预览缺少目标/基线时拒绝猜测；先核对正式地图，在新目录重建并逐项核对需要保留的项目约定。--write 不接受预览地图，避免看似转正却仍写在 drafts 中。

登记能力清单后，可在方面项的 evidence 中提供更准确的候选 refs；否则工具从入口/实现候选中选取范围，仅用于引导阅读。它不推断 caller/callee、配置优先级或执行结果。无直接源码的纯概览不会凭空生成四条行为草稿。

核对模块边界并写入 scope_confirmed 后，`--write` 只刷新已有 `strict-v3` 正式文档的 `agentsmd:draft-navigation` 导航和统计管理区，保留管理区外的原始换行和内容。它不写地图或 ledger，也不初始化正文或 claim。缺少文档、需要重建旧版文档、建表或补行时，整批停止，请先生成预览。

导航更新、章节检查和审阅状态检查使用相同的 Markdown 注释位置。注释内标记前后的空白不影响识别，`<!--agentsmd:draft-navigation-->` 和 `<!-- agentsmd:draft-navigation -->` 表示同一种起始标记。刷新时原位替换唯一的管理区，混用两种写法产生重复区块也会报错。围栏代码、缩进代码、行内代码、HTML 属性和 `<pre>` 示例中的标记不参与配对，包括嵌套在 `<details>` 或 `<div>` 中的示例。HTML 注释和属性内的 `</pre>` 不会提前结束示例。导航与 claim 不得交叉或互相包含。导航的起止标记均不得嵌入 Markdown 表头或数据单元格，管理区可包含完整的统计表。捕获证据和更新导航前均检查原始区间。缺少整个管理区时追加，存在一对标记时只替换该区间。写入前重新解析并核对管理区位置。标记冲突或未闭合示例导致新管理区无法识别时，保留整批原文件。

根文档导航管理区使用“模块地图”标题，其他模块使用“审阅状态与源码统计”。标题下第一条可见内容是生成器根据 `review.scope` 写入的 `审阅状态：…`，缺省范围按 unreviewed 处理。没有直属源码的节点注明实现阅读范围见子模块。若节点声明 `sampled`，预览仍显示抽样提示，完整交付会被拦截。父子模块链接和统计表分开生成。状态和统计都不计入功能点清单。

新版文档的导航管理区与地图和当前统计生成的内容逐项保持一致。区块外的历史进度和业务用语不参与状态校验。调整 `review.scope` 后用当前预览地图重跑 `draft.py` 刷新导航。

导航生成内容需要原样保留。管理区内不添加手写说明，状态行必须可见。旧版正式文档仍可用原格式进行只读检查。

写入前对整份地图校验类型与所有目标，文件只能是 `AGENTS.md` / `AGENTS.<模块>.md`。重复路径（含大小写/Unicode 别名）、源码路径、分析存储/隐藏目录、依赖产物目录、符号链接和共享硬链接会被拒绝。预览目录只能是 `.agentsmd/drafts` 或其子目录，配套 JSON 目标同样禁止链接别名。发现无效目标时不写其他正常目标。

文档与配套 JSON 作为一批写入：先将旧内容与新内容暂存到 `.agentsmd/guide-write/<批次>/` 并保存校验和，再保存 active.json 恢复日志，最后逐文件替换。普通异常自动回滚；进程中断后恢复日志保留，生成和 verify 会停止并提示：

```bash
python3 <skill_dir>/scripts/draft.py --root <项目根> --recover
```

未完成批次恢复旧内容，并移除该批次新增文件；已标记 committed 的批次保留新内容并完成清理。恢复先检查全部目标及备份校验和，若有用户后续编辑或备份损坏则停止，不部分覆盖。用户应先将冲突编辑另存，恢复相应文件到批次前/后版本后重试。原文件权限保留；重复恢复安全。last.json 记录最近批次结果。写入期间其他读取者仍可能看到部分更新，此机制提供中断恢复，不宣称多个文件同时原子切换。

自动初始化的章节有成对的 content 标记和内部 placeholder 标记。替换整个 placeholder，保留外层 content 标记。生成的功能表需要补行并显式确认。新增候选结论带 `agentsmd:draft-claim`。完整交付拦截遗留占位和候选标记。

完整交付适用于全部声明的文档，包括无直接源码的根节点与父级概览。章节内容和结论必须可见。实际未确认事项可在独立的 pending 区块内说明。

标题、导航、示例、审阅进度和统计不能替代业务解释。确认前逐一检查每条说明的具体含义和源码依据，勿仅删除标记、修改状态或刷新指纹。

证据草稿仍单独保存，不覆盖正式 ledger，不自动 capture 或升级确认状态。阅读实现后重写待核实内容，再 capture 并校验；自动框架本身不是完整交付。

## 增量影响

`diff.py --old <旧.json> --new <新.json> --root <项目根> --json` 返回：

- `changes[].symbols`：稳定 ID、body/contract/location/doc/syntax/add/delete 类型和前后范围；重复声明按唯一契约或内容指纹区分，不覆盖同名符号；无法唯一配对时显式报告歧义，采用文件级保守复核。旧式序号 ID 仍可通过前后 ID 与范围辅助匹配。
- `conservative`：是否需要文件级复核；无指纹、顶层未索引变化、增删和契约变化不能只看局部范围。
- `impact.files` / `dependency_causes`：新旧 import 图上的反向传递影响，包含 Go 同包隐式依赖；Go module 标识随快照保存，避免路径重命名使旧边丢失。manifest 改动还会触发所在子树的保守复核。
- `impact.modules` / `claims`：模块文档和需要复核的登记结论；其他方法的独立实现变化可缩小范围。
- `unresolved_imports` / `scope_changed`：外部/别名/范围缺失等限制和扫描范围变化。

JS/TS 支持相对路径、index、reexport 和常见编译后 `.js` 指向 `.ts` 的定位；使用 TypeScript 编译器解析最近的 tsconfig/jsconfig（或 --tsconfig），支持明确配置的 paths/baseUrl 和本地 extends；解析配置及其哈希随快照保存。配置继承越出项目或目标未被扫描时明确报告限制，不猜测别名，不做类型级或动态调用解析。Python 解析基本 module import，复杂包导出需人工确认。每对语言索引单独比较，context 比较补充资产变化；跨语言运行时桥接不在 import 图内。

声明重排仍会触发文件级复核，因为初始化、装饰器或重复定义的行为可能依赖顺序；“只有位置变化”不等于语义不变。行号/格式变化也可能导致链接过期。根模块地图和统计、无引用的新增文件、未标记自由文本仍需检查。源码变更后先审阅文字，最后更新 ledger，避免盲目 capture 隐藏过期结论。

## 结构校验和诊断输出

模块地图、review、capabilities/aspects、证据清单及引用在遍历前检查对象/数组/字符串/整数等类型。错误定位示例为 `modules.$.modules[2].review.capabilities[0].aspects.failure.claims` 或 `evidence.$.claims[0].evidence[1].line`；布尔值不能当行号。结构无效时停止相关读取/写入，保留原文件；未知扩展字段保持兼容。字段校验不替代模块归属、证据范围和结论逻辑审查。

```bash
python3 <skill_dir>/scripts/verify.py --root <项目根> --delivery complete
python3 <skill_dir>/scripts/verify.py --root <项目根> --details
python3 <skill_dir>/scripts/verify.py --root <项目根> --json
# modules.py check 与 evidence.py check/capture 同样支持 --json / --details / --limit
```

默认输出按模块聚合，显示各类问题数量与代表性样例，默认最多 12 个模块组，`--limit` 调整。聚合只影响展示，不吞掉错误或改变退出码；`--details` 展开全部，`--json` 只输出 JSON（无混杂日志），包含 status、error_count、warning_count、groups 和全部 diagnostics。单条诊断含 severity、code、module、document、field、message，跨模块或尚未定位的错误归入项目组。`--strict` 下仅警告也返回失败，JSON status 同步反映结果。
