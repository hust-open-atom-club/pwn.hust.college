# 部署 (Deployment)

```sh
curl -fsSL https://get.docker.com | /bin/sh
git clone https://github.com/hust-open-atom-club/pwn.hust.college.git
cd pwn.hust.college
docker build -t pwncollege/dojo .
docker run --privileged -d \
  -v "$(pwd):/opt/pwn.college:shared" \
  -p 22:22 -p 80:80 -p 443:443 \
  --name dojo pwncollege/dojo
```

这个过程会运行初始设置，包括构建挑战所用的 Docker 镜像。它会根据宿主机的硬件架构来构建镜像。

## 本地设置 (Local Setup)

默认情况下，dojo 会初始化并监听 `localhost.pwn.college` 这个域名（该域名解析到 127.0.0.1）。
这对于本地开发来说没有问题，但如果你想把你的 dojo 服务开放给全世界访问，你需要更新这个设置（参考下文的 [生产环境设置](#生产环境设置-production-setup)）。

初始化所有内容并构建挑战镜像会花费一些时间。
你可以通过以下命令来检查你的容器状态（以及初始构建的进度）：

```sh
docker exec dojo dojo logs
```

一旦设置完成，你应该就可以访问 dojo 了，使用用户名 `admin` 和密码 `admin` 登录。
你 **必须** 在管理员后台修改这些默认的管理员凭据。

## SSH 公钥登录与数据库网络

`sshd` 使用 Compose 的 `default` 网络，通过服务名 `db` 查询已登记的公钥。
数据库需同时加入 `default` 和 `user_network`。只保留后者会导致重建数据库容器后 SSH 公钥登录失败。
此调整保留数据库端口的本机回环绑定，无需向外部开放数据库端口。

更新前可在管理容器内运行 `dojo compose config --quiet` 校验配置。
如需重建数据库容器，请先备份并安排维护窗口。更新后确认数据库健康，再用已登记的公钥验证登录。

## 生产环境设置 (Production Setup)

通过向 `docker run` 命令添加 `-e KEY=value` 参数可以自定义设置过程。
你可以用 `docker stop dojo` 停止已经运行的 dojo 实例，然后用修改后的参数重新运行 `docker run` 命令。

为了更改服务监听的域名，你可以修改 `DOJO_HOST`，例如：`-e DOJO_HOST=localhost.pwn.college`。
为了让它正常工作，你必须通过 DNS 将你的域名正确地指向服务器的 IP 地址。
如果你没有域名，你也可以在 `DOJO_HOST` 参数中直接输入你的 IP 地址。

默认情况下，构建的是一个最小化的挑战镜像。
如果你想要更多你习惯使用的功能，可以修改 `DOJO_CHALLENGE`，例如：`-e DOJO_CHALLENGE=challenge-mini`。
可用的选项如下：

- `challenge-nano`: 一个非常精简的配置。
- `challenge-micro`: 在 nano 的基础上增加了 VSCode。
- `challenge-mini`: 在 micro 的基础上增加了一个精简的桌面环境（默认选项）。
- `challenge-full`: 完整的（超过 70 GB）配置。

当你想在不同硬件架构的平台上部署时，可以使用 `config.env` 文件中的 `ARCH` 参数。该参数的默认值是 `amd64`，如果部署在 ARM 架构上，参数值应为 `arm64`。

更多可配置的参数，请参考在 dojo 目录中创建的 `data/config.env` 文件。

对于 HTTPS 证书，你可以将其复制到名为 `pwncollege_certs` 的挂载卷中。

```sh
# docker inspect pwncollege_certs
[
    {
        "CreatedAt": "2024-04-02T13:03:24Z",
        "Driver": "local",
        "Labels": {
            "com.docker.compose.project": "pwncollege",
            "com.docker.compose.version": "2.20.2",
            "com.docker.compose.volume": "certs"
        },
        "Mountpoint": "/opt/pwn.college/data/docker/volumes/pwncollege_certs/_data",
        "Name": "pwncollege_certs",
        "Options": null,
        "Scope": "local"
    }
]

/opt/pwn.college/data/docker/volumes/pwncollege_certs/_data# ls -al
-rw-r--r-- 1 root root 7769 May 21 10:16 pwn.cse.hust.edu.cn.crt
-rw-r--r-- 1 root root 1704 May 21 10:16 pwn.cse.hust.edu.cn.key
```

通过执行以下命令，HTTPS 证书将会被自动配置：

```sh
dojo compose down
dojo update
```

## 数据库凭据与端口 (Database Credentials and Port)

数据库凭据通过 `data/config.env` 注入（compose 以 `--env-file` 读取），缺失时 compose 会明确报错拒绝启动：

- `MYSQL_ROOT_PASSWORD` / `MYSQL_PASSWORD`：**新部署**由 `dojo-init` 自动生成随机值（`openssl rand -hex 24`）并写入 `data/config.env`；**从旧版本升级的部署**（已存在 `data/mysql` 数据卷且未显式配置）会沿用历史值 `ctfd`，以保证存量数据库卷仍可认证，请尽快按下方流程轮换。
- `MYSQL_USER`（默认 `ctfd`）与 `MYSQL_DATABASE`（默认 `ctfd`）。

密码只允许使用字母、数字与 `.` `_` `-` `~`（RFC 3986 unreserved 字符）：同一值会同时作为 MariaDB 的环境变量和 CTFd `DATABASE_URL` 的一部分，包含保留字符会因 URL 编码歧义导致两端密码不一致，`dojo-init` 会直接拒绝这类值并提示。

mysqld-exporter 的凭据文件 `data/mysql-exporter/.my.cnf` 由 `dojo-init` 在每次启动时按当前密码自动重建（compose 从 `data/` 挂载，不进入 git 目录）。

MariaDB 端口 `13306` 仅绑定在宿主机回环地址（`127.0.0.1:13306:3306`），供本机维护使用，不会暴露到外部接口。平台内部服务（CTFd、exporter 等）均通过 compose 内部网络访问数据库，不经过该端口。

**Docker Engine 版本要求**：Docker Engine 28.0.0 之前的版本存在已知风险——同一二层（L2）网络内的其他主机仍可能直接访问绑定到回环地址的发布端口（28.0.0 起默认网络加固修复了该行为，参见 Docker 官方博客 [Hardening Container Networking by Default](https://www.docker.com/blog/docker-engine-28-hardening-container-networking-by-default)）。生产部署请使用 Docker Engine ≥ 28.0.0，或确保宿主机处于受信任的网络分段。

### 已有部署的密码轮换（含备份验证与回滚）

`MYSQL_*` 环境变量只在数据库卷首次初始化时生效。对已有 `data/mysql` 卷的部署，按以下流程轮换——legacy 升级部署的 root 密码仍是历史值 `ctfd`，建议与应用密码一并轮换。

#### 第 1 步：备份并验证备份可用

```sh
# dojo backup 失败时会清理部分输出并以非零退出，成功会打印文件名
dojo backup

# 用临时 MariaDB 实例做恢复演练（不触碰生产数据）
docker run -d --name verify-db -e MYSQL_ROOT_PASSWORD=verifyonly mariadb:10.4.12
docker exec verify-db sh -c 'until mysql -uroot -p"$MYSQL_ROOT_PASSWORD" -e "SELECT 1" 2>/dev/null; do sleep 1; done'
gunzip < data/backups/<备份文件名>.sql.gz | docker exec -i verify-db mysql -uroot -pverifyonly ctfd
docker exec verify-db mysql -uroot -pverifyonly -e "SELECT COUNT(*) FROM ctfd.users;"
docker rm -f verify-db
# 能查出 users 计数即备份可用；否则先解决备份问题，不要继续轮换
```

#### 第 2 步：在数据库中同时轮换应用密码与 root 密码

```sh
# 用当前生效的 root 密码连接（legacy 部署为 ctfd）
docker exec -i db sh -c 'exec mysql -uroot -p"$MYSQL_ROOT_PASSWORD"' <<'SQL'
ALTER USER 'ctfd'@'%' IDENTIFIED BY '<新应用密码>';
ALTER USER 'root'@'%' IDENTIFIED BY '<新root密码>';
ALTER USER 'root'@'localhost' IDENTIFIED BY '<新root密码>';
FLUSH PRIVILEGES;
SQL
```

#### 第 3 步：写入新配置并重建服务

```sh
# 在 data/config.env 中更新（两个都要）：
#   MYSQL_PASSWORD=<新应用密码>
#   MYSQL_ROOT_PASSWORD=<新root密码>
# 只允许字母数字与 . _ - ~（dojo-init 会在下次启动校验并拒绝其他字符）

dojo compose up -d ctfd db    # db 容器以新环境变量重建
# mysql exporter 的凭据（data/mysql-exporter/.my.cnf）由 dojo-init 重建，
# 轮换当次如需立即同步：手工按新 root 密码更新该文件，或重启 dojo 容器
```

#### 第 4 步：验证

```sh
dojo db -e "SELECT 1;"        # 验证 root 链路（dojo CLI 读容器内新环境变量）
```

另需在平台网页登录一次（验证 CTFd 用新应用密码连库），并确认 Prometheus targets 中 mysqld-exporter 状态为 UP。

#### 回滚（按失败场景二选一）

- *配置错误 / 服务起不来*（数据库本身正常）：把 `data/config.env` 改回旧值，重新 `dojo compose up -d ctfd db`，再验证登录。此场景数据未动，无需使用备份。
- *数据库层异常*：先用当前可用的 root 密码把数据库密码改回旧值（同第 2 步的 ALTER 语句反向执行），更新 `data/config.env` 为旧值并重建服务；若数据受损，再执行 `dojo restore <备份文件名>`（路径相对 `data/backups`）。

## 更新 (Updating)

当更新你的 dojo 部署时，在 `dojo` 源码目录下，官方只支持一种方法：

```sh
docker kill dojo
docker rm dojo
# 拉取最新的代码
git pull
# 重新构建镜像
docker build -t pwncollege/dojo .
# 重新运行容器
sudo docker run --privileged -d \
  -v "$(pwd):/opt/pwn.college:shared" \
  -p 22:22 -p 80:80 -p 443:443 \
  --name dojo pwncollege/dojo
```

这种更新方式会在 dojo 重建期间导致服务中断。

有些更改**可以**在不完全重启的情况下应用，但这并不能保证一定成功。

如果你真的清楚你在做什么（比如你拉取的更新只涉及 `ctfd` 部分），你可以在 `pwncollege/dojo` 容器内部执行以下操作：

```sh
dojo update
```

请注意，`dojo update` 并不能保证一定成功，只有在你完全理解你所更新的每一个提交/更改时才应该使用它。

## 自定义 (Customization)

**所有** dojo 的数据都将存储在 `./data` 目录中。
**【译者注】**：此处的 `./data` 指的是**绑定挂载**到容器内的那个宿主机目录下的 `data` 子目录。如果使用的是命名卷，则这些数据会存在于 Docker 管理的卷中。

登录后，你可以通过访问 `/dojos/create` 页面来添加一个 dojo。Dojo 是包含在 Git 仓库中的。
更多信息请参考 [示例 dojo](https://github.com/pwncollege/example-dojo)。
