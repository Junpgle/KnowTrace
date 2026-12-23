# KnowTrace：测评、答题记录与 BKT 掌握度（含最新盲测模式）

本版完成**后端 API** 的基本测评闭环：已审核题库 → 创建测评 → 作答 → 自动判分 → 保存学习事件 → BKT 更新掌握概率 → 课程学习报告。

可通过 Vue 页面或 Swagger 测试。逐题自适应见[演示与算法指南](ADAPTIVE-LEARNING.md)。此版的 normal 测评按既定顺序从最新、已审核题目中选题，不是自适应测评。

## 更新与启动

在 KnowTrace 仓库根目录执行：

~~~bash
git pull origin main
export KNOWTRACE_TEXT_MODEL=qwen3.5:4b
export KNOWTRACE_VISION_MODEL=gemma4:12b
cd backend
uvicorn knowtrace.main:app --reload
~~~

继续使用已有的 SQLite 数据库；启动时执行现有 schema 的增量 IF NOT EXISTS 初始化，不需要删除数据或重新上传 PDF。

打开 http://127.0.0.1:8000/docs ，版本应为 0.4.0。

## 先确保有已审核题目

你的课程 ID：

4e39a9e6-1d6e-479c-a438-501b3739243e

你之前生成的第一道题的 version_id：

6742b4b8-acd0-46d3-bbd1-122ecca1eae4

如果你已经将题目修订为版本 2，则应**审核最新版本**，旧版本不再作为可选试题。可以用 GET /api/courses/{course_id}/questions 查看最新题目版本和状态；只对确认为正确的题目调用 POST /api/question-versions/{version_id}/review 并提交 {"decision":"approved"}。

## 创建第一次测评

Swagger：POST /api/courses/{course_id}/quiz-sessions

Request body：

~~~json
{
  "count": 1,
  "mode": "normal"
}
~~~

每次测评支持 1–20 道题，题量不能大于当前课程中“最新版本已审核，且主知识点已审核”的可用题目数。第一次只选择 1 道题就够了。

返回的 id 是 session_id；items 中每道题的 quiz_item_id 是接下来提交答案时使用的 ID。

**答题前，测评接口不包含标准答案和解析**。但本地原型的后台管理接口仍可直接查看题目答案，没有区分学生/管理员权限，不应暴露公网。

## 提交答案

Swagger：POST /api/quiz-items/{quiz_item_id}/answer

单选题：

~~~json
{
  "client_request_id": "practice-20261028-001",
  "response": "B",
  "elapsed_ms": 12000
}
~~~

判断题将 response 设为 JSON 布尔值 true 或 false，而不是字符串 "true"。

注意：每次新作答都需要不同的 client_request_id。相同题目用相同 ID 和相同答案重试，会返回已保存的结果，不会重复更新掌握度；想重新练习同一道题，需要创建新测评。

作答后返回 is_correct、correct_answer、explanation，以及 mastery 中的 before、posterior、after（BKT 更新值）。

## 查看测评及学习报告

- GET /api/quiz-sessions/{session_id}：测评进度与已答题结果；全部作答完成时 status 为 completed。
- GET /api/courses/{course_id}/learning-report：累计答题数、正确数、正确率和各知识点的 p_mastery / observations / accuracy。

BKT 初始参数目前固定为 p_initial=0.2、p_learn=0.1、p_guess=0.2、p_slip=0.1，仅用于教学原型。概率是模型估计，不是经过校准的学生能力分数。学习报告中可查看与历史正确率基线的预测对照。

## 自动选模接口

- 新的有效诊断返回 `forecast`。提交、幂等重试和测评详情返回同一份归档。四个 `p_*` 字段为候选概率，`history_size` 为此前有效诊断次数。未作答、盲测、短时间重复和非诊断题不展示本题预测。早期仅有候选概率的记录没有 `selection`。
- `forecast.selection.policy` 的当前值为 `brier_guard_v2`。候选预测版本仍为 `bkt_pool_v2`。`proposal` 为经小样本保护项排序后的候选，`model` 为检查通过后的模型，`probability` 是最终用于计分的概率。`weight` 是候选实际权重，`target_weight` 为限幅前的目标值，`limited` 表示权重因误差上限而降低。以 `probability` 为准，不能用原始候选概率替代混合结果。旧版 `brier_prefix_v1` 直接选用单个概率。
- `insights.scores.selection.current` 只判断下一次是否可以混合。`criteria` 中 `brier` 为原始平均误差，`adjusted` 为加保护项后的分数。`streak`、`recent_gain`、`advantage`、`noise_floor`、`bias` 分别表示连续领先次数、近期累计改善、历史累计改善、波动门槛和近期正确率减 v2 平均预测。具体题目还要检查调整方向。`insights.path` 对证据充分的知识点返回 `prediction_model`、`prediction_weight` 和 `prediction`，与相同状态下提交该知识点时的混合规则相同。
- `reason` 可取 `warmup`（预热）、`leader`（排名一致）、`guard`（保护项改变排名）、`confirm`（等待连续领先）、`recent`（近期优势不足）、`uncertain`（历史差异小于波动门槛）、`calibrated`（近期偏差小）、`direction`（本题方向不符）。方向仅在已知本题候选概率时检查。
- `safety` 的 `n`、`excess`、`limit` 依次为本版实际归档数、相对 v2 的平均 Brier 增量、上限 0.002。`post_n`、`post_excess`、`post_limit` 从第一次实际调整起算，上限 0.005。`allowance` 为下一题可容许的最坏增量，和平均值上限并不相同。[计算方法](../experiments/README.md#保护式自动选模)
- `selection.replay` 从完整历史逐题回放当前规则。缺失的候选预测按以往记录和当时参数重建。`selection.logged` 只计入实际归档的当前策略。各自的 `models.auto`、`models.old` 及四个候选使用相同样本，`old` 按旧规则和当时可用的历史计算。`post_n` 和 `post_delta` 包括恢复 v2 的题。`post_old_delta` 在相同起点和相同题目上给出相对旧选模的平均 Brier 差。`recent_five_delta` 对比最近 5 题和同期 v2，首次调整后不足 5 题时为空。`changed`、`changed_worse` 和 `changed_delta` 只看概率改变的子集。`scores.logged` 继续提供所有同版本候选归档，含未存选择的老数据。
- 读取个人课程历史、选模、判分、写入 `response_forecasts` 与 `forecast_choices`、更新 v1 掌握度在同一写事务内完成。选模函数不接收本题答案。最终概率、权重与依据存入 `basis_json`。失败时一起回滚，无需修改旧表或回填历史。旧记录只提供历史证据，不向本版转入误差额度。

## 自动化回归测试

~~~bash
python -m pip install -r backend/requirements-dev.txt
PYTHONPATH=backend pytest -q backend/tests
~~~

测试使用模拟 AI 响应及临时 SQLite 数据库，不会修改你真实的课程数据库。当前版本的后端 API 尚无用户登录/认证，请仅在可信的本地环境运行。

## 新增：不剧透的候选题盲测

「题库管理」现在提供 **不看答案直接盲测** 入口；也可以从「开始练习 → 练习模式 → 候选题盲测」进入。

- 直接抽取最新版本为 **pending 待审核**、主知识点已审核的候选题，无需先逐题查看正确答案。
- 后端在整套试卷**全部作答完成之前**，不会向练习接口返回正确答案、判对判错或解析；刷新浏览器后未完成的试卷依然不剧透。
- 全部交卷后才能集中对照答案与解析；候选题可能存在答案或知识映射错误，因此只用于**试练与发现疑点**，不作为正式正确率或 BKT 证据。
- 候选题作答会在 SQLite 中单独保留，`learning-report` 的 `provisional_answers` 字段显示试练次数；正式回答次数、正确率和 BKT 只采用非盲测作答。
- 「题目审核」页面会默认遮挡待审核题的标准答案与来源引文，确实需要编辑或核验时可明确选择揭晓。
- 正式练习和自适应诊断仍坚持使用**已审核题目**。批量通过引用校验不等于 AI 答案准确，错误题目应在后续审核中修订或驳回。

接口方面，`POST /api/courses/{course_id}/quiz-sessions` 新增 `source: "approved" | "pending"`，默认 `approved`；候选盲测指定 `{"count":5,"mode":"normal","source":"pending"}`。不能将 `source:"pending"` 与 `mode:"adaptive"` 组合。候选盲测试卷会返回 `blind_pending: true`，未完成时的已答题记录仅回显本人作答，不暴露答案或判断结果。

**注意**：此功能只用于本地单用户可信环境。原有题库管理 API 仍可由管理员访问标准答案，尚未完成多用户隔离与访问控制。

