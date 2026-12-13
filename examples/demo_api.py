"""内置演示 API:mcp-test-server 的默认测试目标。

启动方式::

    python examples/demo_api.py          # http://127.0.0.1:8000
    uvicorn examples.demo_api:app --port 8000

这是一个带 Bearer 鉴权和典型校验规则的用户管理服务,OpenAPI 文档在
``/openapi.json``。为了演示方便:任意非空的账号密码都可以换取令牌。
"""

from __future__ import annotations

from fastapi import Depends, FastAPI, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

TOKEN = "demo-token-123456"

_SEED: dict[int, dict] = {
    1: {"id": 1, "username": "admin", "email": "admin@example.com", "age": 30},
    2: {"id": 2, "username": "alice", "email": "alice@example.com", "age": 24},
    1001: {"id": 1001, "username": "guest", "email": "guest@example.com", "age": 18},
}
_USERS: dict[int, dict] = dict(_SEED)


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, description="登录用户名")
    password: str = Field(min_length=1, description="登录密码")


class UserCreate(BaseModel):
    username: str = Field(min_length=2, max_length=20, description="用户名")
    email: str = Field(pattern=r"^[\w.+-]+@[\w-]+\.[\w.-]+$", description="邮箱")
    age: int = Field(ge=0, le=150, description="年龄")


def create_app() -> FastAPI:
    app = FastAPI(
        title="mcp-test-server demo API",
        version="0.1.0",
        description="内置演示服务:带 Bearer 鉴权与参数校验的用户管理 API。",
    )
    security = HTTPBearer(auto_error=False)

    def require_token(
        credentials: HTTPAuthorizationCredentials | None = Depends(security),
    ) -> str:
        if credentials is None or credentials.credentials != TOKEN:
            raise HTTPException(status_code=401, detail="无效的访问令牌")
        return credentials.credentials

    @app.post("/auth/login", summary="获取访问令牌")
    def login(body: LoginRequest) -> dict:
        """演示服务不校验真实账号,任意非空账号密码均可登录。

        登录会重置演示数据,保证测试用例可以重复执行。
        """
        _USERS.clear()
        _USERS.update(_SEED)
        return {"code": 0, "data": {"token": TOKEN}}

    @app.get("/health", summary="健康检查")
    def health() -> dict:
        return {"status": "ok"}

    @app.get("/users", summary="分页查询用户")
    def list_users(
        page: int = 1,
        size: int = 10,
        _token: str = Depends(require_token),
    ) -> dict:
        items = sorted(_USERS.values(), key=lambda user: user["id"])
        start = (page - 1) * size
        return {"code": 0, "data": {"items": items[start : start + size], "total": len(items)}}

    @app.get("/users/{user_id}", summary="查询单个用户")
    def get_user(user_id: int, _token: str = Depends(require_token)) -> dict:
        user = _USERS.get(user_id)
        if user is None:
            raise HTTPException(status_code=404, detail="用户不存在")
        return {"code": 0, "data": user}

    @app.post("/users", status_code=201, summary="创建用户")
    def create_user(body: UserCreate, _token: str = Depends(require_token)) -> dict:
        user_id = max(_USERS) + 1
        user = {"id": user_id, **body.model_dump()}
        _USERS[user_id] = user
        return {"code": 0, "data": user}

    @app.delete("/users/{user_id}", status_code=204, summary="删除用户(幂等)")
    def delete_user(user_id: int, _token: str = Depends(require_token)) -> None:
        _USERS.pop(user_id, None)

    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8000)
