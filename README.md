# H&M 快时尚零售数据仓库

最后更新：2026-12-22（Asia/Shanghai）

本项目围绕 Kaggle H&M Personalized Fashion Recommendations 竞赛数据建设课程数据仓库。项目使用 Pixi、Python、Apache Doris、Streamlit 和 Docker Compose，仅以 Streamlit 作为分析与可视化展示端。Metabase 及其专用 PostgreSQL 方案已废弃，不再正式接入与交付，相关代码与容器配置仅原地保留作历史原型归档。

## 当前进度

H&M 已确定为当前数据源，首批三张 CSV 已完成 SHA-256、结构和首轮数据质量盘点：交易 31,788,324 行、客户 1,371,980 行、商品 105,542 行；交易日期覆盖 2018-09-20 至 2020-09-22。分析分为基础经营、时尚趋势与商品设计、商品关联和客户行为四个主题，其中六项为核心典型业务问题：经典销售表现与商品结构、线上线下配货决策、品类推新频率与款式延续、线下货架布局调整与线上商城购买推荐、高频优质客户更好的服务与售后、可能流失客户发券策略（合并阶段复购与 90 天后回流，共享 `dws_customer_purchase_dates`）。具体口径见[需求分析](docs/02-需求分析.md)。项目规定渠道 1=线下、2=线上，客户字段 FN 不纳入业务分析。W05 概念、W06 逻辑设计已扩展；Doris 已完成 25 个月分区的全量装载与核对，单月重载验证通过。Streamlit 已接入分析库，是项目的看板入口。详细依据见 [数据质量盘点](docs/附件-数据质量盘点.csv) 和[工作进度](docs/00-工作内容与进度.md)。原始数据位于 Git 忽略目录，不纳入版本库。

三份源文件位于 `data/raw/hm_recommendations/`。[数据工具](src/hm_recommendations/)负责获取、核验和装载，[SQL 脚本](sql/hm_recommendations/)在 Doris 的 `hm_retail_dw` 库中建立明细和汇总表。[Streamlit 看板](apps/streamlit/app.py)从该库查询分析结果。

W13 已形成汇报 PPT 初稿，材料入口、报告章节和录屏彩排路径见 [答辩与交付](docs/11-答辩与交付.md)。

## 常用命令

- `pixi run data-fetch`：从 Kaggle 获取三张核心 CSV。
- `pixi run data-check`：核对文件字节数和 SHA-256。
- `pixi run data-inspect`：盘点字段、记录数、日期范围和异常行。
- `pixi run data-load`：建表并全量装载 H&M。
- `pixi run analytics-install`：写入 Doris 的 DWS、ADS 汇总表，并更新读取视图。
- `pixi run dashboard`：启动 Streamlit 分析看板。
- `docker compose --env-file .env -f deploy/compose.yaml up -d doris-fe doris-be`：启动项目所需的 Doris 容器。
- `pixi run services-status`：查看容器和 Doris 节点状态。

数据清单与结构盘点见 [H&M 数据源选取](docs/12-数据源选取.md) 和 [部署与运行](docs/10-部署与运行.md)。原始数据和凭据不纳入 Git；课程原始材料保留在 `docs/课程原始文档/`。协作规则见 [AGENTS.md](AGENTS.md)。
