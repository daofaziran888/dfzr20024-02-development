# 古籍数字化修复管理平台

图书馆登记古籍、管理修复工序与扫描批次，追踪每册从入库到数字化的全流程。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 古籍登记 | `book` | 古籍 | 书名、著者、版本年代 |
| 修复工序 | `restore` | 修复单 | 古籍编号、损坏描述、修复方案 |
| 纸页检测 | `paper_test` | 检测记录 | 古籍编号、页号、纤维成分 |
| 扫描批次 | `scan_batch` | 扫描批 | 古籍编号、扫描页数、分辨率 |
| 版本比对 | `version_diff` | 比对记录 | 古籍编号、对照版本、异文条数 |
| 库房管理 | `storage` | 库房位置 | 库房编号、架号、层号 |
| 调阅记录 | `lend` | 调阅单 | 古籍编号、调阅人、借出册数、已归册数、待上架册数、归还状态 |
| 归还工作台 | `return_receipt` / `shelf_handover` | 归还回执 / 上架交接单 | 实归册数、保存情况、签收时间、目标/实际架位 |
| 专家鉴定 | `expert` | 鉴定单 | 古籍编号、鉴定领域、指派专家 |
| 损坏报告 | `damage` | 损坏记录 | 古籍编号、损坏类型、发现日期 |
| 数字发布 | `publish` | 数字版本 | 古籍编号、文件大小、开放范围 |
| 编目扩展 | `catalog` | 编目条目 | 古籍编号、分类号、主题词 |
| 读者反馈 | `feedback` | 反馈记录 | 古籍编号、反馈内容、反馈人 |
| 经费项目 | `grant` | 项目档案 | 项目名称、经费来源、金额 |
| 展览策划 | `exhibit` | 展览活动 | 展览主题、展品数量、开展日期 |
| 保险登记 | `insurance` | 保险单 | 古籍编号、保险公司、保额 |
| 释读记录 | `transcript` | 释读稿 | 古籍编号、原文段落、释读结果 |
| 温湿度监控 | `temp_monitor` | 环境数据 | 库房编号、记录时间、温度 |
| 缩微拍摄 | `microfilm` | 缩微胶卷 | 古籍编号、胶卷编号、拍摄帧数 |
| 装帧修复 | `bind_repair` | 装帧记录 | 古籍编号、装帧类型、修复材料 |
| 应急方案 | `emergency` | 应急记录 | 方案名称、适用场景、演练日期 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

## 归还工作台

归还验收与完成上架是两个独立事实，入口在侧边栏「归还工作台」（`/return-workbench`），
后端领域逻辑在 `app/services/returns.py`，路由在 `app/routers/returns.py`。

- 馆员在归还台按调阅单签收**实归册数**与**保存情况**，生成不可回退的归还回执（`return_receipt`），
  同时开具一张列出原架位的上架交接单（`shelf_handover`）。工作台把同一调阅的
  **已归册数**与**待上架册数**分开展示。
- 库房人员按交接单先「领取」（实物由库房接收），再「签收上架」实际架号/层号；
  只有完成上架后，调阅工作台才恢复可借册数。未上架实物不计入下次调阅的可借册数。
- 同一调阅单累计已归册数不能超过实际借出册数；分次归还的回执各自保留实归册数与签收时间。
- 签收支持幂等令牌 `client_token`：响应中断后用同一令牌重试，已签收册数与上架待办不会增加一遍；
  无令牌时短时间内同内容重复提交也按重试处理。
- 临时交接位只能登记「暂存」，不能直接登记为上架；同一正式架位只有一个实物可签收，
  两张交接单选中同一架位时，最早领取（同秒则原单号更小）的一方优先，后来者必须先改配或接收暂存。
  `GET /api/return/handovers/{id}/conflicts` 供两位经办人从原单核对能否继续办理。

主要接口：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/return/workbench` | 归还工作台（实归/待上架分账、回执与交接单） |
| GET | `/api/return/receipts` | 归还回执，可按 `lend_id` 过滤 |
| GET | `/api/return/handovers` | 上架交接单，可按 `status` 过滤 |
| GET | `/api/return/availability` | 各古籍在借/待上架/可借册数 |
| POST | `/api/return/receive` | 馆员签收归还（幂等） |
| POST | `/api/return/handovers/{id}/claim` | 库房领取交接单 |
| POST | `/api/return/handovers/{id}/shelve` | 库房签收实际架位，完成上架 |
| POST | `/api/return/handovers/{id}/reassign` | 改配正式架位 |
| POST | `/api/return/handovers/{id}/temp-holding` | 接收临时暂存（非上架） |
| GET | `/api/return/handovers/{id}/conflicts` | 架位冲突核对与裁决 |

