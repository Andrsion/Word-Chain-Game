# 单词接龙（单人版）

## 功能
- 单人模式：按“上一词末字母 = 下一词首字母”规则接龙
- 每轮倒计时：可在设置中调整（10~30 秒，默认 30 秒），超时直接判负
- 单词有效性校验：优先词典 API，失败时降级到建议接口与本地词库
- 提示：根据当前需要的首字母给出候选词

## 安装依赖
在本目录执行：

```bash
python -m pip install -r requirements.txt
```

## 运行
在本目录执行：

```bash
python word_chain_game.py
```

默认会以原生窗口（pywebview）运行，并使用无边框窗口来嵌入 NiceGUI 页面。

如果你希望使用浏览器模式（传统 Web 页面），执行：

```bash
python word_chain_game.py --browser
```

## 测试
在本目录执行：

```bash
python word_chain_game.py --test
```
