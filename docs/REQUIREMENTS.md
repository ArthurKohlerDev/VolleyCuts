# Requisitos — baseline de planejamento v1.0

## Escopo
Aplicativo local Windows 10/11, um canal simultâneo, Twitch como primeira plataforma e Just Volleyball como primeiro detector. O PC de jogo transmite normalmente; o computador de análise recebe a live pela internet. Publicação externa permanece manual. Sem infraestrutura paga obrigatória.

## Requisitos funcionais
| ID | Requisito |
|---|---|
| RF01 | Conectar conta Twitch via OAuth; desconectar, renovar e indicar autorização inválida. |
| RF02 | Configurar login ou URL do canal, resolver ID estável, selecionar jogo e salvar preferências. |
| RF03 | Modo automático aguarda live; modo manual inicia/para monitoramento; impedir sessões duplicadas. |
| RF04 | Detectar início/fim, reconciliar estado na inicialização e após reconexão. |
| RF05 | Capturar vídeo e áudio acessíveis, manter buffer circular com limite de tempo e espaço. |
| RF06 | Detectar eventos do jogo, sinais de áudio e chat opcional; registrar confiança e timestamp. |
| RF07 | Classificar candidatos, agrupar eventos, evitar sobreposição excessiva e oferecer marcação manual. |
| RF08 | Gerar corte local; criar/baixar clip Twitch somente com consentimento e autorização adequada; fallback local. |
| RF09 | Preservar original, gerar MP4 horizontal e vertical 1080x1920, enquadramento, fundo opcional e áudio normalizado. |
| RF10 | Transcrever localmente, permitir corrigir legendas, sugerir títulos e tags sem inventar fatos. |
| RF11 | Biblioteca com prévia, ajuste de intervalo/enquadramento, aprovação, rejeição, exclusão e exportação. |
| RF12 | Dashboard, monitoramento, cortes, editor, histórico e configurações; mostrar falhas e filas. |
| RF13 | Configurar diretórios, retenção, limites, qualidade, sensibilidade e identidade visual. |
| RF14 | Recuperar conexão e tarefas interrompidas sem perder originais já persistidos. |
| RF15 | Encerrar sessão ao fim da live e finalizar trabalhos pendentes; retornar à espera no modo automático. |

## Valores iniciais propostos
Buffer 180 s; duração alvo 30 s (20 s antes + 5 s depois, com ajuste de janela até 30 s); máximo 60 s para o perfil Twitch; score mínimo 60/100; intervalo 15 s entre candidatos (agrupar antes de descartar); uma renderização simultânea; legendas ativadas; publicação Twitch desativada até consentimento explícito. Limites de disco, quantidade de cortes e retenção serão calibrados antes de uso real. Inicialização com Windows opcional, proposta a validar.

## Requisitos não funcionais
- Prioridade para captura, filas limitadas, backpressure, reconexão com backoff e indicação de degradação.
- Nenhum segredo distribuído no aplicativo; proteção local de tokens, logs redigidos, dados sob controle do usuário.
- Painel em loopback, validar origem/CSRF e caminhos; nenhuma exposição pública padrão.
- Módulos por jogo, testes determinísticos, dependências fixadas e inventário de licenças.
- Referência de homologação: notebook i7-1360P, 16 GB RAM; medir CPU, memória, disco, atraso e backlog. Não garantir desempenho sem teste.
- Metas propostas v1: sessão de 4 h; recall >=80% de destaques anotados, precisão de aprovação >=70%, duplicados <5%. Definir amostra e regra de correspondência em DETECTION.md; não apresentar como resultados atingidos.

## Fora do escopo inicial
Multiplataforma, múltiplos canais simultâneos, publicação automática externa, treinamento generalista de IA, edição profissional completa, hospedagem remota e monetização. Suporte a outros jogos somente em missões futuras.
