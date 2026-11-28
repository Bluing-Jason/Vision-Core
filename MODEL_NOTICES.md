# 本機翻譯模型來源與授權

本更新包含 Argos Translate 1.9 的 Chinese → English 推論模型及 SentencePiece tokenizer。

- 官方套件索引：<https://github.com/argosopentech/argospm-index>
- 模型來源：<https://data.argosopentech.com/argospm/v1/translate-zh_en-1_9.argosmodel>
- 原始套件 SHA-256：`62e7af5a3a48b530e47b7b3e5c78c2de79073ecd815750d2bf3ab35b4a67da2d`
- 模型作者：Jörg Tiedemann、Santhosh Thottingal；OPUS-MT — Building open translation services for the World，EAMT 2020。
- 模型授權：Creative Commons Attribution 4.0 International（CC BY 4.0）。授權全文：<https://creativecommons.org/licenses/by/4.0/legalcode.en>

原始模型 README 保存在 `models/argos/zh_en/README.md`，各推論檔案的雜湊保存在同目錄 `manifest.json`。本更新只抽取必要推論資產，沒有修改模型權重或 tokenizer。

官方 `translate-zt_en-1_9.argosmodel` 繁體套件中的 model.bin、config.json、shared_vocabulary.json、sentencepiece.model 與本包相同；本包共用一份權重處理繁體及簡體。推論前將「馬騮／马骝」正規化為等義詞「猴子」，並按句子與 token 長度分段；事件資料庫的原文不變。

執行套件 CTranslate2、SentencePiece 由一次性安裝器安裝，其各自的授權隨套件提供。事件文字使用本機 CPU 推論，沒有呼叫外部翻譯服務。
