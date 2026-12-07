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

> **本项目定位为「可信局域网内」的临时文件中转工具，未实现认证、加密、路径过滤与频率限制。**
>
> - 配对号即房间名，**任何知道该路径的人都可读写该房间内容**。
> - 服务本身**不区分用户身份**，不提供访问控制。
> - 作者**不对**因部署在不可信网络、公网或错误配置导致的文件泄露、丢失、被覆盖承担责任。
>
> **请勿将本服务直接暴露到公网。** 如果你确实需要公网访问，请自行在外层叠加反向代理、身份认证、HTTPS 与防火墙规则。

使用本项目即表示你已知悉上述风险并自行承担相应后果。

---

## ✨ 特性

- 无账号、无数据库，启动即用
- 用配对号隔离不同的分享空间
- 浏览器端上传，服务端零配置落盘
- 空闲房间自动回收，不占存储

---

## 🚀 快速开始

### 1. 安装依赖

```bash
pip install flask
```

### 2. 目录结构

```
PairBin_Share/
├── app.py
├── templates/
│   ├── index.html
│   └── ShareHost.html
```

> 注意：Flask 默认读取的模板目录名为 `templates`（复数）。

### 3. 启动

```bash
python app.py
```

默认监听 `0.0.0.0:80`。若未使用 root 权限或端口被占用，请自行在 `app.py` 末尾修改 `port`。

### 4. 使用

1. 在同一局域网的设备浏览器打开服务端地址（如 `http://192.168.1.10/`）
2. 在首页输入一个配对号，进入对应房间
3. 上传文件，或点击列表中的文件名下载

---

## 🧩 工作原理（简述）

- 每个配对号对应服务端的一个同名目录
- 上传的文件保存在该目录下，下载直接由该目录提供
- 前端每 30 秒发送一次心跳，后端据此判断房间是否仍在使用
- 长时间无心跳的房间会被后台线程清理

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

> ⚠️ **Security notice**: This project is intended for **trusted LAN use only**. It provides **no authentication, no encryption, no path sanitization and no rate limiting**. Anyone who knows a room path can read and write that room. **Do not expose it to the public internet.** The authors are not responsible for any data leakage or loss caused by misuse or misconfiguration.

### Quick start

```bash
pip install flask
python app.py
```

Then open `http://<server-ip>/` from any device on the same LAN.

### License

Licensed under the **GNU Affero General Public License v3.0**. You may use, modify and redistribute this project freely, provided that:

- Any distributed derivative includes the complete source code under AGPL-3.0.
- If you modify this project and **offer it as a network service**, you must **make your modified source code available to its users**.

See [LICENSE](./LICENSE) for the full text.
