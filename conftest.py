"""pytest 公共夹具（第二周新增）。

关键点一：**测试绝不碰 data/finance.db**
--------------------------------------
接口测试会走真实的 `init_database()` 与请求生命周期，如果沿用默认库路径，
跑一次测试就会把开发者本地的演示数据写脏（甚至删掉别人导入的样例）。
所以在导入 `app.*` 之前把 `DB_PATH` 指向临时目录，`app.core.config` 读到的
就是隔离库；每个用例再清一遍业务表，保证用例之间互不影响。

关键点二：**测试绝不读开发者的 .env 真 Key**
------------------------------------------
`app.core.config` 在导入时会 `load_dotenv(.env)`，而 `.env` 里可能有真实的
LLM / Dify / 百炼 Key。一旦读到，测试就会真的发网络请求：既慢（一次全量跑 100 多秒），
又会让「没配置时应降级」这类用例失败——本地有没有 Key 决定了测试结果，这是不可接受的。
所以这里**显式清空所有密钥类环境变量**（`os.environ` 优先于 `load_dotenv`，不会覆盖），
让测试永远在「零外部密钥」的确定状态下跑。
"""
from __future__ import annotations

import atexit
import os
import tempfile
import uuid

# 只收集正式测试文件：本地经常出现 `test_xxx_1.py` 这类「复制一份再改」的陈旧副本
# （被 .gitignore 忽略、不在仓库里），文件名仍匹配 test_*.py，会被 pytest 收进来，
# 用过期断言把全量测试拖红——审计时 `546 passed, 3 failed` 的 3 个失败全部来自这种副本。
# pytest.ini 只能按目录忽略，通配排除必须写在这里（相对本 conftest 所在目录）。
collect_ignore_glob = ["*_1.py", "tests/*_1.py"]

# 直接放在系统临时目录的**第一层**（不建子目录）：某些受限环境只给临时根目录
# 授予「建文件」权限，子目录里反而写不进去。
_DB_FILE = os.path.join(tempfile.gettempdir(), f"finance-agent-test-{uuid.uuid4().hex[:8]}.db")
os.environ["DB_PATH"] = _DB_FILE
os.environ["ASR_PROVIDER"] = "mock"
# 清空本机 .env 里可能存在的真实 Key，保证「未配置 Key」的降级用例稳定复现
os.environ["ASR_API_KEY"] = ""
os.environ["ASR_MOCK_TEXT"] = "昨天打车 32 块"
os.environ["OCR_PROVIDER"] = "local"
# 钉死用户与鉴权开关：部署环境（.env / compose）可能设成 delivery_check 或开启鉴权，
# 而 DAO 的默认用户是 demo_user、部分用例直接调 DAO——不钉死就会出现「接口按 A 查、DAO 按 B 写」，
# 全量测试在容器里 43 红、在宿主机全绿这种假阴性。测试结果不能取决于部署配置。
os.environ["DEFAULT_USER_ID"] = "demo_user"
os.environ["AUTH_REQUIRED"] = "0"
os.environ["AUTH_DEV_CODE"] = "1"

# 清空密钥，保证测试不联网、结果与开发者本机配置无关（见文件头「关键点二」）
os.environ["LLM_PROVIDER"] = "openai"
os.environ["LLM_API_KEY"] = ""
os.environ["DIFY_API_KEY"] = ""
os.environ["VISION_API_KEY"] = ""
os.environ["ASR_BASE_URL"] = ""
os.environ["ASR_PROTOCOL"] = "chat"


def _cleanup() -> None:
    """跑完把临时库删掉，不在评审机器上留垃圾。"""
    for suffix in ("", "-journal", "-wal", "-shm"):
        try:
            os.unlink(_DB_FILE + suffix)
        except OSError:
            pass


atexit.register(_cleanup)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.core.db import get_connection, init_database  # noqa: E402
from app.main import app  # noqa: E402

_BUSINESS_TABLES = (
    "records",
    "budgets",
    "notifications",
    "sessions",
    "draft_confirmations",
    # 登录态也落库了（第三周），用例之间必须清干净，否则 token / 验证码会互相串
    "auth_codes",
    "auth_sessions",
)


@pytest.fixture(scope="session")
def client() -> TestClient:
    """整个会话共用一个 TestClient（含 lifespan，启动时建表）。"""
    init_database()
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def api(client: TestClient) -> TestClient:
    """干净数据库上的 TestClient：每个用例前清空流水 / 预算 / 提醒。"""
    with get_connection() as conn:
        for table in _BUSINESS_TABLES:
            conn.execute(f"DELETE FROM {table}")  # noqa: S608 —— 表名来自固定白名单
        conn.commit()
    return client


@pytest.fixture()
def conn():
    """直连测试库，供需要预置数据的用例使用。"""
    with get_connection() as connection:
        yield connection
