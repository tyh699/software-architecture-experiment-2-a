# KWIC 命令行程序

要求 Python 3.10 或以上版本，仅使用标准库，无需安装依赖。在本目录打开终端运行以下命令（如果系统使用 `python3` 或 `py -3`，相应替换 `python`）。

## 文件输入

```powershell
python kwic.py --input input.txt --output output.txt
```

可选参数 `--reverse` 按 `str.casefold` 键降序排序，文件和 Socket 输入均支持：

```powershell
python kwic.py --input input.txt --output output.txt --reverse
python kwic.py --listen 127.0.0.1 9000 --output socket-output.txt --reverse
```

默认不传此参数时仍按升序排序，输出与原有行为逐字节一致。降序仍保留重复项；排序键相同的结果保持原输入行顺序及行内移位生成顺序。例如输入两行 `a A`、`z`，降序结果依次为 `z`、`a A`、`A a`。

`input.txt` 必须是 UTF-8，可以带文件开头 BOM。输出路径的父目录需要存在；输出文件不存在时创建，存在时覆盖。输入和输出路径可以相同，程序会在输入全部读取成功后才打开输出文件。

例如输入：

```text
the quick brown
Alpha beta
```

输出为：

```text
Alpha beta
beta Alpha
brown the quick
quick brown the
the quick brown
```

## Socket 输入

在第一个终端启动服务器：

```powershell
python kwic.py --listen 127.0.0.1 9000 --output socket-output.txt
```

看到 stderr 中的 `Listening on 127.0.0.1:9000` 后，在第二个终端执行客户端示例：

```powershell
python -c "import socket; s = socket.create_connection(('127.0.0.1', 9000)); s.sendall('the quick brown\nAlpha beta\n'.encode('utf-8')); s.shutdown(socket.SHUT_WR); s.close()"
```

服务器只接受一次 TCP 连接，接收该连接中的所有行。客户端调用 `shutdown(socket.SHUT_WR)` 关闭写端，或者直接关闭连接，都会产生 EOF。服务器读到 EOF 后排序、写入输出并退出。发送空行不会结束连接；最后一行不需要换行符。客户端一直保持写端开启时，服务器会继续等待。可用 Ctrl+C 中断等待。

`--listen HOST PORT` 指定监听地址和端口；端口范围为 0–65535，0 表示由系统分配空闲端口，实际端口会在就绪消息中显示。支持本机可用的 IPv4 或 IPv6 地址。默认示例仅绑定本机回环地址。

## 文本规则与事件驱动结构

- 文件输入和 Socket 输入使用相同的 `utf-8-sig` 增量解码，只去掉整个输入开头的可选 BOM。文本中其他位置的 U+FEFF 会保留。非法 UTF-8 报错。
- CRLF、LF、CR 都作为行结束符处理；每行使用无参数 `str.split()` 按 Unicode 空白分词，跳过空行或全空白行，词之间用一个 ASCII 空格连接。
- 对包含 n 个词的一行，从起始词位置 0 到 n−1 生成全部 n 个循环移位，保留重复项，不修改单词大小写、标点或 Unicode 规范形式。
- 使用 `sorted(shifts, key=str.casefold, reverse=reverse)` 稳定排序，`reverse` 默认为 `False`，传入 `--reverse` 时为 `True`。排序键是完整的规范化移位字符串的 casefold 结果，按 Python 字符串字典序比较；不是依赖地区设置的拼音或自然语言排序。升序和降序的同键结果均保留输入行顺序及行内移位生成顺序，降序不会整体翻转升序结果。
- 输出 UTF-8 无 BOM，使用 LF，每条结果末尾均有 LF。空输入生成零字节文件。Windows 下同样不会生成 CRLF。

程序采用同步事件总线实现隐式调用。各处理组件订阅事件，由总线按注册顺序通知；输入适配器只发布原始行和完成事件，不直接调用移位、排序或输出组件：

```text
文件 / Socket → raw_line → LineNormalizer → words → CircularShifter
                                                     ↓ shift
                                                 Alphabetizer
输入 EOF → input_complete → Alphabetizer → sorted → FileOutput
```

事件总线逐行同步发布，因此移位收集顺序自然对应输入行顺序和起始词位置。只有 `input_complete` 事件才触发排序与输出。事件驱动无需额外线程或异步框架；Socket 读取是阻塞式的，UTF-8 字符和 BOM 可以跨网络读取块。

为了全局稳定排序，程序在内存中保存所有移位，适用于可以容纳全部结果的数据规模。输出写入并非原子替换，写入期间发生磁盘错误可能留下部分结果。

## 参数和错误

```powershell
python kwic.py --help
```

必须提供 `--output FILE`，并且在 `--input FILE` 与 `--listen HOST PORT` 中选择一种。成功退出码为 0；参数错误为 2；文件、Socket 或编码错误为 1；Ctrl+C 中断为 130。错误写入 stderr。输入读取或解码失败时不会启动输出写入。

## 自动化测试

```powershell
python -m unittest discover -s tests -v
```

测试无第三方依赖，使用临时目录与系统自动分配的本机 TCP 端口。覆盖：

- 移位生成顺序、多行字典序、重复项、Unicode casefold 同键稳定性。
- 文件与 Socket 两种模式的可选降序、同键跨行及行内稳定性、重复项保留、默认升序字节兼容，以及降序空输入、仅 BOM 和全空白输入；应用接口默认值与显式排序选项。
- 开头 BOM、非开头 BOM、Unicode 空白、空输入、仅 BOM、空白行、混合换行和末行无换行。
- 精确输出字节（UTF-8 无 BOM、LF、末尾 LF），以及相同输入输出路径。
- 单次 Socket 多行输入、逐字节发送 UTF-8/BOM、关闭写端且保持读端开启、完整关闭连接、空连接。
- 参数互斥和必填校验、端口校验、缺失文件、不可写输出目标、非法 UTF-8。
- 事件订阅通知顺序与排序前的移位生成顺序。
