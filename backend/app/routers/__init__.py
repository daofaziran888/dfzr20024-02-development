"""业务路由汇总：所有模块共用一套资源路由，由领域服务完成分派。"""
from __future__ import annotations

from app.routers import cross_module, resource, returns

# returns 含固定路径 /api/return/...，必须在动态的 resource 路由之前注册。
ROUTERS = [cross_module, returns, resource]
