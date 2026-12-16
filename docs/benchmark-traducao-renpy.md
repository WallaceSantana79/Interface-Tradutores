# Comparativo de tradução automática Ren'Py

Medição exploratória no Windows com 48 falas fictícias, incluindo textos de menu, expressões idiomáticas, placeholders, aspas escapadas e quebras de linha escapadas. Nenhum diálogo de jogo foi usado. Os motores locais não estão integrados ao app.

| Motor | Tempo total | Falas válidas sem recuperação local | Falas válidas no final |
| --- | ---: | ---: | ---: |
| Google não oficial, ritmo econômico | 18,23 s | Não medido | 48/48 |
| Chrome Translator, en → pt | 6,60 s | 37/48 | 48/48 |
| Argos, en → pt-BR, modelo 1.9 | 1,76 s | 34/48 | 48/48 |

- **Google:** fluxo atual do app, com intervalo mínimo de 1 s entre requisições. Foram 18 requisições, um lote refeito individualmente e uma fala recuperada por trechos. Não houve HTTP 429 nessa amostra.
- **Chrome:** navegador em perfil temporário. Foram 4,83 s de inicialização do tradutor e 0,84 s para traduzir e recuperar 11 falas. O [Translator API](https://developer.chrome.com/docs/ai/translator-api) pode precisar baixar componentes e modelos.
- **Argos:** inferência direta com o modelo inglês → português brasileiro do [Argos Translate](https://github.com/argosopentech/argos-translate), em CPU. O carregamento levou 0,15 s e a inferência com recuperação, 1,50 s. Foram recuperadas 14 falas. Isso não mede o servidor HTTP do LibreTranslate.

Validade significa que o resultado passou nas verificações estruturais do tradutor Ren'Py, não que a tradução esteja correta. Por exemplo, o Chrome traduziu *spill the beans* como “derrame o feijão”; o Argos acertou “desembuche”, mas omitiu *No way* em outra fala. Recuperar uma frase em trechos manteve os marcadores, mas em alguns casos trouxe pontuação extra ou prejudicou a concordância. Esses tempos não são uma previsão para projetos de milhares de falas.

## Reproduzir

Cada execução exige um caminho de saída novo e gera um JSON com as traduções e o resultado da validação por fala.

```powershell
python scripts/benchmark_renpy_translation.py google --output google.json
python scripts/benchmark_renpy_translation.py chrome --output chrome.json
python scripts/benchmark_renpy_translation.py argos --argos-model C:\caminho\modelo-extraido --output argos.json
```

O primeiro comando usa a internet. O segundo requer o Chrome instalado e o pacote Python `playwright`; usa um perfil temporário, sem acessar o perfil normalmente usado no navegador. O terceiro requer `ctranslate2` e `sentencepiece` (testados com 4.9.3 e 0.2.3) e a pasta extraída do [modelo en → pt-BR 1.9](https://argos-net.com/v1/translate-en_pb-1_9.argosmodel) que contém `sentencepiece.model` e `model/`.
