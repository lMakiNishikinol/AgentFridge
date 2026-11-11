# nutrition-core 0.1.0

标准库纯算术发行包，Python 3.12，hatchling构建，wheel导入fridge_nutrition。
REGISTERED_POLICIES只登记两个已冻结的完整版本组合；resolve/verify_versions拒绝未知和混搭。
不登记新的公共契约版本，不依赖数据库或模型。双策略及边界详见tests/README.md。

本批同时提供backend正式本地依赖、uv.lock和app/integration/nutrition.py内部T06包装。
estimate_portions接受原始Item列表及SourceRef，按LEGACY计算最终份量；
返回public_result（旧NutritionResult）和calculation（完整核心结果，保留fiber_g）。
输入保持旧14整数/4小数域；最终公共输出也验证旧Amount范围。
已是actual_portion基准时按其明确份量比例，不自动再次按每100g乘算。
无资料查询、路由注册、数据库或发布行为；包装器的业务错误映射仍由调用入口承接。

构建/安装验证位于F:\smart_yolo\.local\nutrition-packaging：
三个wheel（core、固定公共DTO、agents）安装于全新venv，未设置PYTHONPATH，
所有导入来自site-packages；消费201项加核心96项，共297 passed。
agents锁定快照在该环境按requirements.lock.txt实际安装验证；不改变共享Conda环境。
backend另用UV_PROJECT_ENVIRONMENT指定backend-venv，uv sync --locked成功；
uv.lock仅增加本地core依赖及目录包，不更新其他版本。backend为virtual项目，
从应用根运行python -m pytest，应用正常按自身入口目录导入，不注入PYTHONPATH。
T06专属测试使用--confcutdir=tests/nutrition_core，避免加载数据库fixture；
不连接数据库、不执行迁移。wheel、环境、下载缓存和测试输出均在F盘，不提交。

依赖分支：core与backend配置/T06在feat/b-nutrition-core；
agents配置/锁及安装消费测试在feat/b-analysis-consumption-20261110。
A统一整合两个分支，不把本地路径依赖可解析误认为分支已经合并。
公共lifecycle.kj_to_kcal未修改，仍由A维护兼容导出。

## 2026-11-11 嵌套输入加固

补五项复现：列表类型的basis.kind/basis.unit/quantity.unit，以及字典/布尔密度，
原先触发TypeError或AttributeError而非结构化结果。现先检查嵌套形状，
返回INVALID_ITEM及全null营养值；有效输入的数值、范围与双策略版本不变。
T06包装先消费核心的形状校验结果，再执行旧Amount边界校验，
验证通过前不返回公共结果。另补三项无效Item包装测试。

源码核心101项通过；构建并重装core wheel后，清除PYTHONPATH，
实际从site-packages导入，消费206+核心101+公共DTO60，共367项通过（6.96s）。
后端专属测试26项通过（0.94s），使用独立安装环境，不加载数据库fixture。
这些验证不需要A的真实入口，不证明数据库授权或生产发布已联通。

### 密度引用类型加固

继续检查换算边界时复现：source_ref/source_version为True、1、列表、字典、
纯空格或制表符时，原truthy检查仍返回ready并进行ml/g换算，12项回归先失败。
现要求Density既定字符串字段为非空白字符串，且食品引用精确一致，
不将数字版本或其他对象隐式转换为字符串；引用原文不strip改写。
不符合时返回INVALID_DENSITY_REFERENCE，不输出部分营养总量。
这只检查核心引用形状，不证明来源真实性；后端仍负责来源版本与授权核验。
有效输入算术及两套版本口径不变，业务入口仍不自动开放ml换算。
核心源码113项通过；重新构建/安装wheel、清除PYTHONPATH后，
实际从site-packages导入，应用206+核心113+公共DTO60联合379项通过。
