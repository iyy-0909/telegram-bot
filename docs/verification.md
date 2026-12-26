# 本地隔离验收

从项目根目录运行。支持 Linux x86_64、CPython 3.11（含 venv 和 pip）、Node.js 22 和 npm 10。海外开发副本先运行 `source .codex-run/dev-kit/env.sh`。首次运行需访问公开软件包仓库，预留约 3 GiB 临时空间。

```bash
python -I tools/verify.py
```

每次创建独立目录，输出位置见第一行。验收脚本只复制源码、前端静态资源和依赖清单，不加载业务环境变量、真实登录会话或已有数据库。它不会启动 `backend/run.py`、部署、写回清单或更新工作区依赖。

- 安装 `backend/requirements.txt` 和 `backend/requirements-test.txt`，执行 `pip check`，按直接依赖递归核对版本及可选依赖。验证 FFmpeg、FFprobe、H.264 与 AAC 编码器，调用项目的 RapidOCR 模型加载器。
- 在临时 SQLite 库连续运行两次 `init_db`，再运行 `backend/tests/` 和后端根目录的 `test_*.py`，其中包含合成旧库升级、重复执行及备份恢复测试。
- 按桌面、移动顺序分别执行 `npm ci`、Node 测试和生产构建，限制并发和 Node 堆内存。加 `--keep-builds` 会保留两个 `dist` 目录，可继续浏览器验收。
- CI 使用合成数据和模拟外部服务。临时 Python 测试进程通过审计钩子拦截非本机网络请求。该钩子只覆盖 Python 的相关事件。需要全进程断网时，在已预热缓存的隔离执行环境禁用外网，再用 `--offline`。

## 如何判定

退出码 0 表示所有阶段通过。安装、预检或建库失败时会标明后续未运行的阶段。测试失败、跳过、取消、待实现或没有收集到用例，均返回非零。警告单列，保留原日志。

`summary.json` 汇总阶段状态、耗时、测试计数及警告，`pytest.xml` 和 `pytest.log` 可定位用例、跳过原因及失败详情。各端的 `*-tests.log`、`*-build.log` 和版本日志可供复查。临时环境自动清理。报告默认保存在系统临时目录，可用 `--output` 指定留存目录，不要公开原始日志。

## 重复验收和依赖升级

以下两次使用独立虚拟环境、临时数据库和前端依赖目录，只复用下载缓存。缓存目录应由当前用户独占，避免与其他项目混用。

```bash
cache="$(mktemp -d)"
python -I tools/verify.py --cache "$cache" --keep-builds
python -I tools/verify.py --cache "$cache" --offline
```

后端镜像仍读取 `backend/requirements.txt`，两端使用各自的 `package-lock.json`。精确版本针对上述 Python 和平台，系统库、容器基础镜像及部署用的系统 FFmpeg 需要单独验证。测试专用的 [ffmpeg-binaries](https://pypi.org/project/ffmpeg-binaries/1.1.0/) 不进入后端运行清单。

升级时先单独运行下列命令，它从 `backend/requirements.in` 的直接依赖范围解析候选，使用全新的 wheel 目录。失败时保留原锁定组合。通过后审查报告中的 `resolved.txt` 与现有运行清单的差异，按需单独更新，随后再跑两轮固定版本验收。前端升级单独审查各自的 lockfile。

```bash
python -I tools/verify.py --upgrade-check
```

依赖管理依据见 [pip 可重复安装说明](https://pip.pypa.io/en/stable/topics/repeatable-installs/) 和 [npm ci 文档](https://docs.npmjs.com/cli/v10/commands/npm-ci/)。
