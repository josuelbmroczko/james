# James

Assistente de voz estilo Jarvis + câmera de segurança num Raspberry Pi 3,
com a IA pesada rodando no notebook.

```
 Raspberry Pi 3  (dono dos dados, funciona sozinho)      Notebook  (só o pesado)
 ├─ detecta fala (energia do som, ~1% CPU)        ──►     ├─ Whisper: fala → texto (GPU)
 ├─ alarmes, lembretes, cuidados (agenda)         ◄──     ├─ qwen3:4b (Ollama): entende e devolve AÇÕES
 ├─ anotações e listas (SQLite)                           ├─ memória permanente (memoria.json)
 ├─ câmera: vídeos de movimento (4 fotos/s)               └─ Piper: voz natural
 ├─ executa as ações e confirma o que fez
 ├─ rosto, listas e vídeos no monitor
 └─ painel web  http://<ip-do-pi>                 ◄── celular / computador
```

A IA nunca executa nada sozinha: ela devolve uma ação, o Pi executa e só confirma o que
realmente fez. Pedidos comuns são entendidos direto no Pi (instantâneo, sem notebook).

## Falando com ele
| Pedido | Exemplo |
|---|---|
| Alarme / timer | "James, me acorda às 7 e meia" · "timer de 10 minutos" · "para" · "soneca" |
| Lembrete | "me lembra de tirar a roupa do varal daqui a 20 minutos" |
| Cuidado (repete) | "me lembra de tomar o remédio de pressão todo dia às 8" |
| Anotações | "anota que ..." · "minhas anotações" |
| Listas | "coloca arroz e café na lista de compras" · "o que tem na lista de compras?" · "marca o 2" |
| Vídeos | "teve movimento?" · "mostra os vídeos de hoje" · "abre o número 3" · "próximo" · "próxima pasta" |
| Apagar | "apaga o número 2" · "apaga esse vídeo" · "desfaz" (tudo vai pra lixeira por 7 dias) |
| Tela | "o que tem dentro de você?" · "fecha" |
| Câmera | "tira uma foto" · "liga/desliga a vigilância" · "para de gravar" |
| Conversa | "vamos conversar" (sem precisar dizer James) · "tchau" |
| Memória | conte coisas sobre você · "esquece tudo sobre mim" |
| **Finanças** | "gastei 45,90 no mercado" · "recebi 3 mil de salário" · "quanto gastei esse mês?" · "qual meu saldo?" |
| Contas e orçamento | "adiciona a conta de luz de 150 que vence dia 10 todo mês" · "paguei a luz" · "define orçamento de 800 pro mercado" |
| **Se programar** | "aprende a ver o clima de Curitiba" → ele escreve, testa e pergunta "instalo?" → "sim" |
| Habilidades | "quais habilidades você tem?" · "melhora a habilidade do clima pra dizer se vai chover" · "mostra o código do clima" · "remove a habilidade do dólar" |

## Personalidade e memória
- Personalidade padrão `genio` (cínico, sarcástico e leal, sem palavrão). Para a versão educada:
  `set JAMES_PERSONALIDADE=educado` antes de `iniciar_cerebro.bat`.
- Memória: fatos sobre você (`memoria.json`), conversa recente salva (`historico.json`) e diário com
  resumos das conversas antigas (`diario.json`). Tudo fica no notebook e nunca vai pro GitHub.

## Diário de conversas
Tudo que o James ouve e responde vai pra `pi/conversas.jsonl` (rota usada, ações, tempo). Veja no Gerenciador,
aba Histórico de conversas: é a base pra corrigir o que ele entende errado.

## Habilidades (como ele se programa com segurança)
O código é escrito pela IA no notebook e o Pi: (1) valida — só módulos seguros, sem `open`, `os`,
`eval`, atributos internos; (2) testa num processo isolado com limite de memória, CPU e tempo;
(3) só instala depois do seu "sim". Ficam em `pi/habilidades/` (com backup ao alterar/remover).

## Notebook
1. `cerebro\instalar_cerebro.bat` (uma vez)
2. `cerebro\iniciar_cerebro.bat` (com o app do Ollama aberto)

## Raspberry Pi
- Instalar: `bash ~/james/instalar.sh` · Disco de fotos: `bash ~/james/preparar_hd.sh /dev/sda`
- Logs: `journalctl -u james -f` · Reiniciar: `sudo systemctl restart james`
- Desempenho: `python3 ~/james/medir.py`
- Ajustes: `~/james/config.json` com as chaves de `config.py` que quiser mudar.
