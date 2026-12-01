# Captura — implementação em andamento

Esta branch ainda não disponibiliza captura, buffer de disco, exportação nem biblioteca local de cortes. O diagnóstico e os contratos presentes são componentes preliminares; não habilite captura em produção nem considere a Missão 05 concluída.

## Ferramentas para desenvolvimento

O extra opcional `capture` fixa Streamlink 8.6.3 para Python 3.12. O arquivo `requirements-lock.txt` fixa as dependências do ambiente de testes no Windows. A aplicação inicia mesmo sem ferramentas de captura instaladas. O endpoint local `GET /api/v1/capture/dependencies` verifica as ferramentas sem acessar canais Twitch e não devolve caminhos dos executáveis.

No Windows, no ambiente virtual do projeto:

```powershell
python -m pip install -r requirements-lock.txt
python -m pip install --no-deps --no-build-isolation -e '.[capture]'
python -m streamlink --version
ffmpeg -version
ffprobe -version
```

Para os testes, usa-se a compilação Windows FFmpeg/FFprobe `n8.1.3-1018-g945159fc5b` de 30/11/2026, obtida de [FFmpeg-Builds](https://github.com/FFmpeg-Builds/FFmpeg-Builds/releases/tag/autobuild-2026-11-30-12-45). O script de CI baixa o arquivo fixo e verifica SHA-256 `69f58130894c67902d03a475cc3faec8ed621118f803b32a954d430035762264` antes de extrair apenas os executáveis em diretório temporário. Não são incluídos binários no repositório. Para executar os testes de mídia localmente, aponte `VOLLEYCUTS_TEST_FFMPEG_DIR` para a pasta com ambos os executáveis.

Streamlink é licenciado sob BSD-2-Clause; consulte sua [licença](https://github.com/streamlink/streamlink/blob/8.6.3/LICENSE). FFmpeg é LGPL ou GPL conforme a compilação; a compilação de teste escolhida é GPL. Consulte a [documentação de licenciamento do FFmpeg](https://ffmpeg.org/legal.html) e as licenças das dependências antes de qualquer distribuição.

## Contratos preliminares

Os descritores de fonte aceitam somente um login Twitch canônico ou padrões sintéticos fixos. O índice de linha temporal usa PTS informados pela mídia, identifica épocas e recusa janelas com lacunas, mudanças de codec ou sequência incompleta. Reservas impedem a remoção dos metadados mais antigos até que sejam liberadas. A inspeção FFprobe usa acesso Windows por handle, bloqueio dos diretórios gerenciados e leitura restrita a arquivos locais.

Os contratos ainda não estão ligados ao supervisor, a processos de captura, a uma fila de renderização ou a armazenamento de segmentos. Nenhuma transmissão real foi acessada ou homologada.

## Medição preliminar em fonte sintética

Foi executado FFmpeg isoladamente durante 605,5 segundos com `testsrc2` em 1280×720 a 30 fps, áudio senoidal de 48 kHz e codificação H.264/AAC. Um script experimental manteve os 16 segmentos anteriores e o segmento em gravação. O processo terminou com código 0. Foram observados pico de 31.386.788 bytes e 17 segmentos, pico de memória residente do FFmpeg de 175.181.824 bytes, e 184,75 segundos de CPU em 605,5 segundos de duração: média de 30,51% de um núcleo lógico. As métricas não incluem o processo de controle; não medem taxa de E/S nem o serviço do aplicativo.

O teste confirma apenas esse experimento sintético, não valida captura integrada, estabilidade do buffer do aplicativo, sincronização de cortes ou desempenho no notebook de homologação. A compilação utilizada vem da linha 8.1, identificada por commit posterior à tag 8.1.3, e não deve ser confundida com uma versão final exata.
