# Tradutor de Mangá, Manhwa e Webtoon

Editor web local: detecta texto, faz OCR, traduz para português do Brasil e redesenha a página.

## Instalação (Linux ou GitHub Codespaces)

```bash
sudo apt-get update
sudo apt-get install -y tesseract-ocr tesseract-ocr-{eng,kor,jpn,jpn-vert,chi-sim,chi-tra,rus,spa}
pip install -r requirements.txt
```

No Windows, instale o Tesseract com esses idiomas e coloque-o no PATH.

### Tradutor (escolha pelo menos um)

**Ollama (recomendado, usa contexto e glossário):** instale em https://ollama.com e rode

```bash
ollama pull qwen2.5:7b      # tradução
ollama pull qwen2.5vl:7b    # análise visual dos balões (OLLAMA_VISION_MODEL troca o modelo)
```

Um modelo de 7B pede cerca de 8 GB de RAM e é lento sem GPU. Em máquina fraca, baixe um menor
e defina `OLLAMA_MODEL` (a qualidade cai).

**Argos (leve, frase a frase, sem contexto):** `pip install argostranslate`, depois instale os
pacotes de idioma. Para origens diferentes do inglês são necessários os pares `xx→en` e `en→pt`:

```python
import argostranslate.package as p
p.update_package_index()
want = {("en","pt"), ("ko","en"), ("ja","en"), ("zh","en"), ("zt","en"), ("ru","en"), ("es","en")}
for pkg in p.get_available_packages():
    if (pkg.from_code, pkg.to_code) in want:
        p.install_from_path(pkg.download())
```

## Uso

```bash
python app.py
```

Abra http://127.0.0.1:5000 (no Codespaces, use a porta encaminhada e deixe-a **privada**).

1. Importe as fontes na "Biblioteca de fontes" e associe cada uma à categoria (nomes
   reconhecidos são associados sozinhos). Sem o arquivo real, é usada uma fonte substituta.
2. Informe a obra e o idioma. Em "Memória da obra", aprove ou corrija os termos sugeridos.
3. Envie as páginas e toque em "Traduzir".
4. Revise: contorno tracejado = leitura incerta. Arraste sobre a imagem para criar uma região.
5. "Exportar ZIP" baixa as páginas prontas.

## O que esperar (limites)

- **OCR:** o Tesseract erra bastante em letras de quadrinho estilizadas, coreano/japonês
  decorativo e onomatopeias desenhadas. Leituras incertas não são aplicadas sozinhas.
- **Classificação:** o modelo com visão analisa um recorte ao redor de cada texto; sem ele, vale só
  a forma. Modelos locais erram em categorias sutis, então revise. A análise soma tempo por região.
- **Confiança:** os valores de tradução e categoria vindos do Ollama são autoavaliação do modelo,
  não uma medida. "Fonte" indica apenas se o arquivo da categoria está instalado.
- **Remoção do texto:** funciona bem em fundo liso; sobre desenho ou degradê pode deixar marcas.
- **Grito:** "Grito" usa Adam Kubert e "Grito intenso" usa Shout Out (divisão definida por mim).

Dados das páginas e a memória de cada obra ficam em `data/`. Correções manuais são reaproveitadas
quando o mesmo texto aparece de novo.
