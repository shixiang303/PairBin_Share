# PairBin_Share

> 局域网内基于配对号（房间号）的临时文件中转站 —— 一个轻量的 Python 小工具。

![](https://img.shields.io/badge/license-AGPL--3.0-blue)
![](https://img.shields.io/badge/python-3.8%2B-blue)
![](https://img.shields.io/badge/scope-LAN%20only-orange)

---

## 📌 这是什么

PairBin_Share 是一个跑在局域网里的极简文件分享服务。

- 在浏览器里输入一个**配对号（房间号）**，进入对应的"房间"
- 向房间里**上传 / 下载**文件
- 房间**无人访问**一段时间后，后端自动清理该房间及其文件

典型场景：家里旧手机 / 树莓派 / 一台常开的电脑作为服务端，手机、平板、电脑在同一 WiFi 下互传文件，不用登录、不用装客户端。

---

## ⚠️ 安全声明（请先读这段）

> **本项目定位为「可信局域网内」的临时文件中转工具，未实现账号认证与访问频率限制。**
>
> - 配对号即房间号，**任何知道该路径的人都可读写该房间内容**。
> - 服务本身**不区分用户身份**，不提供账号权限控制；默认使用本地自签名 HTTPS 加密局域网传输。
> - 作者**不对**因部署在不可信网络、公网或错误配置导致的文件泄露、丢失承担责任。
>
> **请勿将本服务直接暴露到公网。** 如果你确实需要公网访问，请自行在外层叠加反向代理、身份认证、正式证书与防火墙规则。

使用本项目即表示你已知悉上述风险并自行承担相应后果。

---

## ✨ 特性

- 无账号、无数据库，启动即用
- 用配对号隔离不同的分享空间，房间文件独立存放在 `data/rooms/` 目录
- 默认开启本地 HTTPS 加密传输（自动生成包含本机局域网 IP 的自签名证书，亦支持传入自定义证书）
- 浏览器端上传，同名文件自动保留序号不覆盖
- 空闲房间自动回收，不占存储

---

## 🚀 快速开始

### 1. 安装依赖

```bash
pip install -r requirements.txt
```

> 说明：`cryptography` 用于自动生成包含局域网 IP SAN 的本地 HTTPS 证书；如未安装该库且系统已安装 `openssl` 命令行工具，也会自动回退使用 `openssl` 生成。

### 2. 目录结构

```
PairBin_Share/
├── requirements.txt
├── PairBin_Share/
│   ├── app.py
│   ├── ssl_utils.py
│   └── templates/
│       ├── index.html
│       └── ShareHost.html
└── tests/
    └── test_app.py
```

> 注意：Flask 默认读取的模板目录名为 `templates`（复数）。

### 3. 启动

```bash
cd PairBin_Share
python app.py
```

默认开启本地 HTTPS 并监听 `0.0.0.0:443`，首次启动会自动在 `PairBin_Share/certs/` 下生成自签名证书（局域网设备首次访问时浏览器提示“不安全/信任自签名证书”，确认继续即可）。

常用启动参数（也支持同名环境变量 `PAIRBIN_PORT`、`PAIRBIN_TTL` 等）：

```bash
# 非 root 用户或 443 端口被占用时，改用 8443 端口
python app.py --port 8443

# 使用自定义 HTTPS 证书与私钥
python app.py --cert /path/to/fullchain.pem --key /path/to/privkey.pem

# 仅使用明文 HTTP（默认监听 80 端口，可配合 --port 指定）
python app.py --no-https --port 8080

# 自定义房间空闲回收时间（秒，默认 600）
python app.py --port 8443 --ttl 1800
```

### 4. 使用

1. 在同一局域网的设备浏览器打开服务端地址（如 `https://192.168.1.10/` 或 `https://192.168.1.10:8443/`）
2. 首次访问确认信任本地自签名证书后，在首页输入配对号进入对应房间（`/room/<配对号>`）
3. 上传文件，或点击列表中的文件名下载

---

## 🧩 工作原理（简述）

- 每个配对号对应服务端 `data/rooms/` 下的一个独立子目录，与源码及模板完全隔离
- 上传的文件经过文件名清洗与路径校验后保存在房间目录中，下载强制以附件形式提供
- 进入房间、上传、下载以及前端每 30 秒发送的心跳都会刷新房间活跃时间
- 长时间无活跃记录的房间（默认 600 秒）会被后台线程自动清理

---

## 📄 许可证

本项目以 **GNU Affero General Public License v3.0（AGPL-3.0）** 发布。

Copyright (C) 2025 ShiXiang

你可以自由地使用、修改、再分发本项目，但需遵守以下核心义务：

- 分发本项目或其衍生作品时，必须**附带完整源代码**，并以 AGPL-3.0 授权。
- 若你修改本项目并**将其作为网络服务提供给他人使用**，必须同时**向使用者公开修改后的源代码**。

协议全文见 [LICENSE](./LICENSE) 或 <https://www.gnu.org/licenses/agpl-3.0.html>。

> 简而言之：**可以改，可以用，但改了之后无论分发还是线上提供服务，都必须开源。**

---

## 🤝 贡献

欢迎提交 Issue 与 Pull Request。提交即表示你同意以 AGPL-3.0 授权你的贡献。

---

## 🙏 致谢

最初只是给自己在可信局域网里传文件写的小玩意，感谢每一位使用者与贡献者。

---

## English

### PairBin_Share

A minimal, room-based temporary file relay for your **trusted local network**.

Enter a room number in the browser, upload and download files, and idle rooms are cleaned up automatically. No accounts, no database, no client app.

> ⚠️ **Security notice**: This project is intended for **trusted LAN use only**. While room paths and filenames are sanitized and local HTTPS encryption is enabled by default, it still provides **no authentication and no rate limiting**. Anyone who knows a room path can read and write that room. **Do not expose it to the public internet.** The authors are not responsible for any data leakage or loss caused by misuse or misconfiguration.

### Quick start

```bash
pip install -r requirements.txt
cd PairBin_Share
python app.py
```

By default, local HTTPS is enabled on `0.0.0.0:443` with an auto-generated self-signed certificate (including detected LAN IPs in SAN). Accept the self-signed certificate prompt in your browser, or customize options as needed:

```bash
python app.py --port 8443        # Use non-privileged port
python app.py --no-https --port 8080  # Disable HTTPS if needed
python app.py --cert cert.pem --key key.pem  # Use custom TLS cert
```

Then open `https://<server-ip>/` from any device on the same LAN.

### License

Licensed under the **GNU Affero General Public License v3.0**. You may use, modify and redistribute this project freely, provided that:

- Any distributed derivative includes the complete source code under AGPL-3.0.
- If you modify this project and **offer it as a network service**, you must **make your modified source code available to its users**.

See [LICENSE](./LICENSE) for the full text.
