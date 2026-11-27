# Publicar o site na Cloudflare (gratuito, uso comercial permitido)

O site é só arquivos (pasta `site`). A Cloudflare Pages publica direto do GitHub, sem limite de
tráfego no plano gratuito. O mapa próprio (`site/mapa/belem.pmtiles`, 9 MB) vai junto: não precisa de
R2 nem de outro serviço.

Limites do plano gratuito que importam aqui (o site está dentro com folga):
- até 20.000 arquivos por site (o site tem ~1.250);
- até 25 MB por arquivo (o maior é o mapa, 9 MB).

## 1. Criar a conta (você)
1. Entre em https://dash.cloudflare.com/sign-up e crie a conta da empresa (e-mail e senha são seus).

## 2. Ligar o site ao GitHub (uma vez só)
1. No painel: **Workers e Pages** → **Criar** → aba **Pages** → **Conectar ao Git**.
2. Autorize a Cloudflare no GitHub e escolha o repositório **sonosotrosx00/Mapas-de-Planejamento**.
3. Configuração do build:
   - Ramificação de produção: `main`
   - Predefinição de framework: **Nenhuma**
   - Comando de build: *(deixe vazio)*
   - Diretório de saída do build: `site`
4. **Salvar e implantar.** Em 1 a 2 minutos o site fica em `https://<nome-do-projeto>.pages.dev`.

Daí em diante, todo envio para o GitHub (por exemplo `python atualizar_site.py --subir`) publica sozinho.

## 3. Endereço próprio (opcional)
Para usar algo como `mapas.belemlimpa.com.br`: no projeto, **Domínios personalizados** →
**Configurar um domínio** e siga o passo a passo. Quem administra o domínio `belemlimpa.com.br`
precisa criar o registro (CNAME) que a Cloudflare indicar.

## 4. Pôr a consulta na página da Belém Limpa (opcional)
No WordPress da Belém Limpa, num bloco de HTML:

```html
<iframe src="https://<endereço-do-site>/#/endereco" style="width:100%;height:900px;border:0" loading="lazy"
        title="Coleta no seu bairro"></iframe>
```

## 5. Depois de publicado
- Confira o endereço novo e, se estiver tudo certo, o projeto da Vercel pode ser desligado.
- O arquivo `site/vercel.json` pode ficar (não atrapalha a Cloudflare).
