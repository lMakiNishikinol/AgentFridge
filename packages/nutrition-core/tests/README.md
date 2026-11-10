# nutrition-core 离线交付说明

代码基线 cacd0244a7eeaf11aa0a86412f40ce067d4867d6，分支 feat/b-nutrition-core，目录 F:\smart_yolo\AgentFridge-b-nutrition-core。
授权文档位于后续文档提交257ec38的 docs/协作/食品分析/实施答复与授权.md；后续文档不改变代码基线。旧工作区、两个加固/接口提交及未提交文档均保留，没有跨分支整合。

## 两种验证层次

- test_legacy_compatibility.py：显式precision=28、HALF_EVEN下直接调用共同基线fridge_bridge.lifecycle.kj_to_kcal，对比新实现及A给出的固定预期。只证明真实旧kJ helper的值/拒绝域兼容。核心异常NutritionError与旧Pydantic ValidationError不同，A负责包装映射。
- test_portion_specification.py：验证A新制定的份量、单位、汇总和双策略规范，不声称验证了尚未实现的T06份量执行器。

## 接口与限制

入口从fridge_nutrition导入：calculate(items,versions)、verify_versions(actual,expected)、kj_to_kcal(value)、parse_decimal(value,field)；输入使用Item/Nutrient/Basis/Quantity/Density/Versions标准库dataclass。

calculate返回Result：status、nutrients、units、versions、missing_fields、error、raw_items。原始字符串无损复制，不修改输入。任一必需项某营养未知，该总量null，其他已知字段仍可计算；错误不输出部分总量。不生成来源授权、库存事实或发布状态。

字段：energy_kcal、protein_g、fat_g、carbs_g、sodium_mg及fiber_g。carbohydrate_g由调用层显式适配；缺失纤维保留null，不补0。调用方应明确其业务完整度所需字段。

原始值限非负定点字符串，14位整数/8位小数；拒绝float、指数、负值、空白和非有限值，不截断。克重正且<=10^9、最多8位小数。每批1至100项。旧kj_to_kcal输入另严格保持14位整数/4位小数域，不接受null；外层null跳过换算。

授权基准：per_100g显式100g；per_serving显式1serving；batch/actual_portion按明确同单位基准折算；unspecified返回缺项。piece/serving不推算重量。ml↔g仅在同食品密度及来源/版本引用明确时使用；真实性须由后端核验。同单位ml可按明确基准比例计算，不提供per_100ml基准。营养单位归一包含kJ→kcal、g→mg。

**②首期业务接入仍限per_100g＋明确克重**，核心能力不自动开放数据库、业务入口或T06其他基准。

单位先归一，按value×amount÷basis计算未量化贡献，按传入冻结manifest顺序求和，最后一次quantize。两策略均从原始值计算，不二次舍入；上下文用全新Context隔离精度、舍入、traps及flags。

| 策略 | precision/运算舍入 | 最终位数 | calculation_version | rounding_version | display_version |
| --- | --- | --- | --- | --- | --- |
| LEGACY | 28/HALF_EVEN | 4 | t06-decimal28-v1 | t06-4dp-half-even-v1 | t06-display-4dp-v1 |
| ANALYSIS | 50/HALF_UP | 2 | nutrition-decimal50-v1 | nutrition-2dp-half-up-v1 | nutrition-display-2dp-v1 |

缺失、未知、混用版本拒绝；Result回显版本，verify_versions要求实际组合与预期完全一致。该函数不代替A公共注册或manifest授权核验。输出固定小数位，不将展示值回流算术。新结果可以超过旧Amount表示范围，T06包装器由A另行校验旧契约边界。

## 运行隔离

使用现有F:\smart_yolo\.local\conda-envs\b-agents\python.exe，不安装依赖或editable包。PYTHONPATH仅本工作区packages/nutrition-core/src及packages/bridge-contracts/src；Python使用-B、PYTHONDONTWRITEBYTECODE=1、PYTEST_DISABLE_PLUGIN_AUTOLOAD=1，关闭追踪。

TEMP/TMP/TMPDIR、APPDATA/LOCALAPPDATA、XDG_CACHE_HOME分别定向F:\smart_yolo\.local\nutrition-core下专属目录并先创建。运行前打印并断言fridge_nutrition.__file__与fridge_bridge.__file__均在本工作区。pytest参数：

```text
packages/nutrition-core/tests -q -p no:cacheprovider
--basetemp=F:/smart_yolo/.local/nutrition-core/pytest-final
```

纯测试不联网、不连接数据库、不调用模型，产物不纳入源码。

本批最终结果：96 passed in 0.35s（旧helper兼容25项、新份量规范及边界71项）。首轮83项通过；追加范围用例时发现一个手工黄金预期算错（94 passed、1 failed），用标准库Fraction独立核对最大范围公式后修正预期，再完整通过96项，未为该预期修改计算实现。所有7个交付文件完成语法/空白检查。源码导入实际来自本工作区，没有依赖共享环境中旧editable指向。

获准整理本地提交后，提交前使用同一实现完整复核：96 passed in 0.49s，专属basetemp为F:\smart_yolo\.local\nutrition-core\pytest-precommit。测试后未修改实现或测试；本次仅本地提交，不推送、不创建PR、不跨分支整合。

## 待A接线

A提供pyproject、公共注册/依赖维护、T06包装与异常映射、manifest预期版本及公共DTO；②再按后续授权做analysis消费适配。本批未改这些配置或入口，未做安装验证。食品身份、密度来源、固定资料视图、授权与原子发布由后端核验。
