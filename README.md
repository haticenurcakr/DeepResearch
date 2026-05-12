# Yerel RAG Tabanli Belge Analiz Sistemi

Bu proje, PDF, DOCX ve TXT belgelerini yerel ortamda analiz etmek icin gelistirilmis Flask tabanli bir RAG uygulamasidir. Sistem belge yukleme, FAISS + BM25 hibrit arama, yerel GGUF buyuk dil modelleriyle soru-cevap, Word raporu, PowerPoint sunumu, zihin haritasi, Mermaid diyagrami ve Turkce sesli ozet uretimi gibi ozellikleri destekler.

## Ozellikler

- PDF, DOCX ve TXT belge yukleme
- Belge parcalama ve indeksleme
- FAISS tabanli anlamsal arama
- BM25 tabanli anahtar kelime aramasi
- CrossEncoder ile yeniden siralama
- Yerel GGUF modelleriyle belgeye dayali soru-cevap
- Word raporu ve PowerPoint sunumu uretimi
- Zihin haritasi ve Mermaid diyagram uretimi
- Piper TTS ile Turkce sesli ozet uretimi

## Kurulum

```bash
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
python app.py
```

Uygulama varsayilan olarak su adreste calisir:

```text
http://127.0.0.1:5000
```

## Model Dosyalari

Model dosyalari buyuk oldugu icin repoya dahil edilmemistir. Gerekli yerel modeller `models/` klasorune manuel olarak eklenmelidir.

Beklenen ornek model yollarindan bazilari:

- `models/qwen2.5-1.5b-instruct-q4_k_m.gguf`
- `models/Llama-3.2-3B-Instruct-Q4_K_M.gguf`
- `models/Phi-3-mini-4k-instruct-q4.gguf`
- `models/e5-small/`
- `models/rerank-cross-encoder/`
- `models/piper/tr_TR-dfki-medium.onnx`

## Not

Bu repo yalnizca uygulama kodlarini icerir. Kullanici belgeleri, sohbet gecmisi, indeks dosyalari, uretilen raporlar, ses dosyalari, sunumlar ve model dosyalari GitHub'a yuklenmemelidir.
