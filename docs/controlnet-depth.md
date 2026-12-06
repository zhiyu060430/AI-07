# ControlNet 深度约束部署

在有 NVIDIA GPU 的部署主机上，从项目根目录执行 `./start.ps1 -Gpu -Rebuild`（Windows）或 `sh ./start.sh --gpu --rebuild`（Linux）。首次准备会将 ControlNet 的配置和约 723 MB 的 FP16 权重下载到平台的 Docker 模型卷。下载脚本固定上游版本并校验权重的 SHA-256。部署主机准备完成后，团队成员通过浏览器登录同一平台即可使用。

在 3D 编辑器的「数据合成」中选择背景增强或火焰重绘，然后勾选「ControlNet 深度约束」。如果编辑器提供「确认基础图后增强」，请先生成基础图，再展开该面板。增强任务会读取 Blender 导出的深度图。背景增强保留火焰像素。火焰重绘后的候选框需要人工复核。

使用仓库的 `compose.yaml` 部署时，可单独执行 `docker compose run --rm assets --only controlnet-depth` 准备模型。该命令使用同一固定版本和校验值。
