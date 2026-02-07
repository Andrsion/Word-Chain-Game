# 单词接龙（单人版）

## 功能
- 单人模式：按“上一词末字母 = 下一词首字母”规则接龙
- 每轮倒计时：可在设置中调整（10~30 秒，默认 30 秒），超时直接判负
- 单词有效性校验：优先词典 API，失败时降级到建议接口与本地词库
- 提示：根据当前需要的首字母给出候选词

## 安装依赖
在 `Word-Chain-Game` 目录执行：

```bash
python -m pip install -r requirements.txt
```

## 运行
在 `Word-Chain-Game` 目录执行：

```bash
python word_chain_game.py
```

默认以 Web 模式运行（适合 Render/Fly/Railway 等云部署）。

如果你希望使用原生窗口模式（更“桌面应用”），先安装：

```bash
python -m pip install -r requirements-desktop.txt
```

然后执行：

```bash
python word_chain_game.py --native
```

## 测试
在 `Word-Chain-Game` 目录执行：

```bash
python word_chain_game.py --test
```
