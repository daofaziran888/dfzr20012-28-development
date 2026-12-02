"""业务路由汇总：通用资源路由 + 可引用候选集专用路由。

ROUTERS 保持“路由模块”列表的既有约定，main.py 逐个取 ``module.router`` 注册。
专用候选集路由包含 /api/knowledge/candidates 等固定路径，排在通用资源路由之前，
避免 /api/{module}/{entry_id} 的整型路径参数抢先匹配。
"""
from __future__ import annotations

from app.routers import citation, resource

ROUTERS = [citation, resource]
