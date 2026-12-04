"""兼容入口：公共夹具与测试环境统一在仓库根 `conftest.py` 配置。

历史上这里还有一份几乎相同的 conftest，各自把 `DB_PATH` 指到不同的临时库；
但根 conftest 会先被导入，`app.core.config` 在导入时就已经读走了根级的 `DB_PATH`，
所以这里再改环境变量实际不生效，只会让人误以为改这个文件就能换库。

现在只保留根级配置，`pytest tests` 与 `pytest`（含根级
`test_two_month_ledger.py`）都会自动继承根 conftest 的 `client` / `api` / `conn` 夹具。
"""
