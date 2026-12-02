> 本地环境准备见 [RUNNING.md](RUNNING.md)。当前执行环境不提供 Docker，不要先尝试 `docker compose`。

# 城市公厕开放索引

便民服务目录值班员维护公厕开放通告与维护撤单，生成带发布游标的可导航公厕清单。便民目录值班员增量发布公厕更正单。导航结果需同时满足街区范围、开门日历和抵达时刻。

## 快速运行

在工程根目录执行以下命令。Python 使用 3.11，运行只需要标准库。

```sh
PYTHONPATH=src python3 -m civic_facilities demo
PYTHONPATH=src python3 -m civic_facilities seed
PYTHONPATH=src python3 -m civic_facilities request sample_data/request.json
PYTHONPATH=src python3 -m unittest
```

`demo` 单次输出正常请求、增量变更、异常结果和回滚结果，使用临时目录。演示查询为 `loo borough:harbor`。撤下一条通告并把余下通告的结束时间改成未知，验证目录给出空结果和原因。

容器启动后可查看服务状态及当前发布版。

```sh
docker compose up -d --build
curl -sf http://127.0.0.1:18201/healthz
curl -sf http://127.0.0.1:18201/routes
curl -sf http://127.0.0.1:18201/api/facilities/find \
  -H 'Content-Type: application/json' --data-binary @sample_data/request.json
```

`seed`、`request`、`publish`、`rollback`、`health`、`routes`、`serve` 可通过 `python3 -m civic_facilities --help` 查看。`--db` 指定持久化位置，默认 `var/catalog.sqlite`。Compose 数据存放在命名卷中，重建服务容器后仍有效。支持具备 pytest 的环境直接执行 `pytest -q`。

回执复查与“东门封闭/西门开放/绕行路/无障碍台阶”裁决链路可运行：

```sh
python3 scripts/demo_receipt_recheck.py
PYTHONPATH=src python3 -m pytest tests/test_receipt_recheck.py -q
```

## 使用说明

- [接口、数据和发布约定](docs/SPEC.md)
- [业务模块与边界操作](docs/DEPTH.md)
- [回执复查与续行（M8）](docs/RECEIPT-RECHECK.md)
- [实际演练步骤](docs/OPERATIONS.md)
- [维护时的隐私与权限约定](docs/ACCESS.md)
