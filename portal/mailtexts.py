"""
Texts of the portal's e-mail messages (Documentation/adr/0004-e-mail.md, decision 8): British English and Brazilian
Portuguese here, the other languages of the interface (Documentation/adr/0014-interface-languages.md) in
mail_languages.json, in the same form ({language: {"signature": …, "texts": {message: [subject, body]}}}).

Each message has a subject and a plain text per language, with {placeholders} filled in by compose(). Every
message ends with the same signature: the operator's name (RESOLVER_ORG_NAME) and the portal's address. The HTML
alternative is made from the plain text (escaped, paragraphs, links made clickable), so the two never differ.

The development tests check that every language has the same messages with the same placeholders
(dev-tests/portal/test_mail.py, test_i18n.py). A new message needs every language and a category in notify.TEMPLATES.
"""
import html
import json
import os
import re
import string

LANGUAGES = ("en-GB", "pt-BR")
DEFAULT_LANGUAGE = "en-GB"

SIGNATURE = {
    "en-GB": "—\n{operator}\nLink management portal: {portal}\n\n"
             "This message was sent automatically by the GS1 Digital Link resolver of {operator}. "
             "Please do not reply to it.",
    "pt-BR": "—\n{operator}\nPortal de gestão de links: {portal}\n\n"
             "Esta mensagem foi enviada automaticamente pelo resolver GS1 Digital Link de {operator}. "
             "Por favor, não responda.",
}

TEXTS = {
    "invite": {
        "en-GB": ("Your account in the link management portal",
                  "Hello,\n\n"
                  "An account was created for you in the link management portal of {operator}, where the links "
                  "of GS1 Digital Link QR codes are managed.\n\n"
                  "User name: {user}\n\n"
                  "To choose your password and start, open this link within {hours} hours:\n\n"
                  "{link}\n\n"
                  "The link works once. If it has expired, ask your administrator to send a new invitation. If "
                  "you did not expect this message, you can ignore it."),
        "pt-BR": ("Sua conta no portal de gestão de links",
                  "Olá,\n\n"
                  "Uma conta foi criada para você no portal de gestão de links de {operator}, onde são geridos os "
                  "links dos QR codes GS1 Digital Link.\n\n"
                  "Nome de usuário: {user}\n\n"
                  "Para escolher a sua senha e começar, abra este link em até {hours} horas:\n\n"
                  "{link}\n\n"
                  "O link funciona uma vez. Se ele tiver expirado, peça ao seu administrador um novo convite. Se "
                  "você não esperava esta mensagem, pode ignorá-la."),
    },
    "password-recovery": {
        "en-GB": ("Choose a new password",
                  "Hello,\n\n"
                  "Someone asked to choose a new password for the user {user} in the link management portal. "
                  "If it was you, open this link within {minutes} minutes:\n\n"
                  "{link}\n\n"
                  "The link works once. If you did not ask for it, ignore this message: your password has not "
                  "changed and nobody can change it without this link."),
        "pt-BR": ("Escolha uma nova senha",
                  "Olá,\n\n"
                  "Alguém pediu para escolher uma nova senha para o usuário {user} no portal de gestão de links. "
                  "Se foi você, abra este link em até {minutes} minutos:\n\n"
                  "{link}\n\n"
                  "O link funciona uma vez. Se você não pediu, ignore esta mensagem: a sua senha não mudou e "
                  "ninguém pode mudá-la sem este link."),
    },
    "password-reset-admin": {
        "en-GB": ("Your password was reset",
                  "Hello,\n\n"
                  "An administrator reset the password of the user {user} in the link management portal. Your "
                  "previous password no longer works.\n\n"
                  "To choose a new one, open this link within {minutes} minutes:\n\n"
                  "{link}\n\n"
                  "The link works once. If it has expired, use \"Forgot your password?\" on the sign-in page."),
        "pt-BR": ("A sua senha foi redefinida",
                  "Olá,\n\n"
                  "Um administrador redefiniu a senha do usuário {user} no portal de gestão de links. A sua senha "
                  "anterior não funciona mais.\n\n"
                  "Para escolher uma nova, abra este link em até {minutes} minutos:\n\n"
                  "{link}\n\n"
                  "O link funciona uma vez. Se ele tiver expirado, use \"Esqueceu a senha?\" na página de acesso."),
    },
    "password-changed": {
        "en-GB": ("Your password was changed",
                  "Hello,\n\n"
                  "The password of the user {user} in the link management portal was changed on {when} (UTC). "
                  "Every other open session of the account was ended.\n\n"
                  "If it was you, there is nothing to do. If it was not, use \"Forgot your password?\" on the "
                  "sign-in page at once and tell your administrator."),
        "pt-BR": ("A sua senha foi trocada",
                  "Olá,\n\n"
                  "A senha do usuário {user} no portal de gestão de links foi trocada em {when} (UTC). Todas as "
                  "outras sessões abertas da conta foram encerradas.\n\n"
                  "Se foi você, não há nada a fazer. Se não foi, use \"Esqueceu a senha?\" na página de acesso "
                  "imediatamente e avise o seu administrador."),
    },
    "email-changed-old": {
        "en-GB": ("Your e-mail address was changed",
                  "Hello,\n\n"
                  "An administrator changed the e-mail address of the user {user} in the link management portal "
                  "on {when} (UTC). Messages about the account will no longer come to this address.\n\n"
                  "If you did not ask for the change, tell your administrator."),
        "pt-BR": ("O seu endereço de e-mail foi trocado",
                  "Olá,\n\n"
                  "Um administrador trocou o endereço de e-mail do usuário {user} no portal de gestão de links em "
                  "{when} (UTC). As mensagens sobre a conta não virão mais para este endereço.\n\n"
                  "Se você não pediu a troca, avise o seu administrador."),
    },
    "email-changed-new": {
        "en-GB": ("Your e-mail address in the link management portal",
                  "Hello,\n\n"
                  "This address is now the e-mail address of the user {user} in the link management portal. "
                  "Messages about the account (password changes, recovery links) will come here.\n\n"
                  "If you do not know this account, tell the portal's administrators."),
        "pt-BR": ("O seu endereço de e-mail no portal de gestão de links",
                  "Olá,\n\n"
                  "Este é agora o endereço de e-mail do usuário {user} no portal de gestão de links. As mensagens "
                  "sobre a conta (trocas de senha, links de recuperação) virão para cá.\n\n"
                  "Se você não conhece esta conta, avise os administradores do portal."),
    },
    "sign-in-failures": {
        "en-GB": ("Sign-in attempts to your account",
                  "Hello,\n\n"
                  "The user {user} could not sign in to the link management portal after several wrong "
                  "passwords in {minutes} minutes, the last on {when} (UTC).\n\n"
                  "The account is not locked: each address that keeps trying waits longer between attempts, so "
                  "you can still sign in from your own computer. If it was you, use \"Forgot your password?\" on "
                  "the sign-in page if you need to. If it was not, someone may be trying to guess your password: "
                  "tell your administrator."),
        "pt-BR": ("Tentativas de acesso à sua conta",
                  "Olá,\n\n"
                  "O usuário {user} não conseguiu entrar no portal de gestão de links depois de várias senhas "
                  "erradas em {minutes} minutos, a última em {when} (UTC).\n\n"
                  "A conta não está bloqueada: cada endereço que continua tentando espera cada vez mais entre as "
                  "tentativas, e você ainda pode entrar a partir do seu computador. Se foi você, use \"Esqueceu a "
                  "senha?\" na página de acesso, se precisar. Se não foi, alguém pode estar tentando adivinhar a "
                  "sua senha: avise o seu administrador."),
    },
    "api-key-created": {
        "en-GB": ("A new API key was created",
                  "Hello,\n\n"
                  "The user {user} created the API key \"{name}\" ({id}) for {scope} on {when} (UTC), with the "
                  "scopes {scopes}. It expires on {expires} (UTC).\n\n"
                  "Whoever holds the key can use the portal's API within those scopes until it expires or is revoked. "
                  "If you did not create it, revoke it at once in the portal (API keys) and tell your administrator."),
        "pt-BR": ("Uma nova chave de API foi criada",
                  "Olá,\n\n"
                  "O usuário {user} criou a chave de API \"{name}\" ({id}) para {scope} em {when} (UTC), com os "
                  "escopos {scopes}. Ela expira em {expires} (UTC).\n\n"
                  "Quem tem a chave pode usar a API do portal dentro desses escopos até ela expirar ou ser revogada. "
                  "Se não foi você que a criou, revogue-a imediatamente no portal (Chaves de API) e avise o seu "
                  "administrador."),
    },
    "api-key-expiring": {
        "en-GB": ("An API key expires soon",
                  "Hello,\n\n"
                  "The API key \"{name}\" ({id}) you created for {scope} expires on {expires} (UTC). The systems that "
                  "use it will then be refused.\n\n"
                  "To keep them working, create a new key in the portal (API keys), put it in those systems and "
                  "revoke the old one."),
        "pt-BR": ("Uma chave de API expira em breve",
                  "Olá,\n\n"
                  "A chave de API \"{name}\" ({id}) que você criou para {scope} expira em {expires} (UTC). Os "
                  "sistemas que a usam passarão a ser recusados.\n\n"
                  "Para mantê-los funcionando, crie uma chave nova no portal (Chaves de API), coloque-a nesses "
                  "sistemas e revogue a antiga."),
    },
    "import-stopped": {
        "en-GB": ("Your import was stopped",
                  "Hello,\n\nThe spreadsheet import you started in the link management portal was stopped before it finished, because your account changed: its role, organisation or state, or the session you applied it from was ended (a new password, a reset, or signing out elsewhere).\n\nRecords created: {created}\nRecords updated: {updated}\nRecords that failed: {failed}\nRecords not written: {left}\n\nThe records written stay. If you may still change records, open the portal and import the spreadsheet again. If you did not expect this, tell your administrator."),
        "pt-BR": ("A sua importação foi interrompida",
                  "Olá,\n\nA importação de planilha que você iniciou no portal de gestão de links foi interrompida antes de terminar, porque a sua conta mudou: o papel, a organização ou a situação, ou a sessão em que você a aplicou foi encerrada (uma senha nova, uma redefinição ou a saída das outras sessões).\n\nCadastros criados: {created}\nCadastros atualizados: {updated}\nCadastros com falha: {failed}\nCadastros não gravados: {left}\n\nOs cadastros gravados continuam. Se você ainda pode alterar cadastros, abra o portal e importe a planilha de novo. Se não esperava por isto, avise o seu administrador."),
    },
    "import-finished": {
        "en-GB": ("Your import has finished",
                  "Hello,\n\n"
                  "The spreadsheet import you started in the link management portal has finished:\n\n"
                  "Records created: {created}\nRecords updated: {updated}\nRecords that failed: {failed}\n\n"
                  "The details are in the portal while the page stays open, and in the audit trail.\n\n"
                  "You receive this message because you chose it in Options → E-mail."),
        "pt-BR": ("A sua importação terminou",
                  "Olá,\n\n"
                  "A importação de planilha que você iniciou no portal de gestão de links terminou:\n\n"
                  "Cadastros criados: {created}\nCadastros atualizados: {updated}\nCadastros com falha: {failed}\n\n"
                  "Os detalhes estão no portal enquanto a página continuar aberta, e na trilha de auditoria.\n\n"
                  "Você recebe esta mensagem porque a escolheu em Opções → E-mail."),
    },
    "linkcheck-finished": {
        "en-GB": ("Your link check has finished",
                  "Hello,\n\n"
                  "The check of every record's links you started in the link management portal has finished: "
                  "{urls} addresses checked, {problems} with a problem.\n\n"
                  "The record list shows which records have problems.\n\n"
                  "You receive this message because you chose it in Options → E-mail."),
        "pt-BR": ("A sua verificação de links terminou",
                  "Olá,\n\n"
                  "A verificação dos links de todos os cadastros que você iniciou no portal de gestão de links "
                  "terminou: {urls} endereços verificados, {problems} com problema.\n\n"
                  "A lista de cadastros mostra quais cadastros têm problemas.\n\n"
                  "Você recebe esta mensagem porque a escolheu em Opções → E-mail."),
    },
    "alert-resolver-down": {
        "en-GB": ("Alert: the resolver is not answering",
                  "Hello,\n\n"
                  "The resolver of {operator} has not answered the portal's checks through the proxy since {since}. "
                  "Scans of GS1 Digital Link QR codes may be failing.\n\n"
                  "Address checked: {url}\nProblem: {problem}\n\n"
                  "On the server, \"docker compose ps\" shows which service is down and \"docker compose logs "
                  "--tail=50 web-service frontend-proxy-service\" why. You will receive a message when it answers "
                  "again, and a reminder every 24 hours meanwhile.\n\n"
                  "You receive this message as a server administrator; you can switch alerts off in Options → "
                  "E-mail."),
        "pt-BR": ("Alerta: o Resolver não está respondendo",
                  "Olá,\n\n"
                  "O Resolver de {operator} não responde às verificações do portal pelo proxy desde {since}. As "
                  "leituras de QR codes GS1 Digital Link podem estar falhando.\n\n"
                  "Endereço verificado: {url}\nProblema: {problem}\n\n"
                  "No servidor, \"docker compose ps\" mostra qual serviço parou e \"docker compose logs --tail=50 "
                  "web-service frontend-proxy-service\" o motivo. Você receberá uma mensagem quando ele voltar a "
                  "responder, e um lembrete a cada 24 horas enquanto isso.\n\n"
                  "Você recebe esta mensagem como administrador do servidor; pode desligar os alertas em Opções → "
                  "E-mail."),
    },
    "alert-resolver-up": {
        "en-GB": ("Resolved: the resolver is answering again",
                  "Hello,\n\n"
                  "The resolver of {operator} answers the portal's checks again ({url}). It had stopped answering "
                  "on {since}.\n\n"
                  "You receive this message as a server administrator; you can switch alerts off in Options → "
                  "E-mail."),
        "pt-BR": ("Resolvido: o Resolver voltou a responder",
                  "Olá,\n\n"
                  "O Resolver de {operator} voltou a responder às verificações do portal ({url}). Ele tinha parado "
                  "de responder em {since}.\n\n"
                  "Você recebe esta mensagem como administrador do servidor; pode desligar os alertas em Opções → "
                  "E-mail."),
    },
    "alert-backup-failed": {
        "en-GB": ("Alert: the daily backup did not succeed",
                  "Hello,\n\n"
                  "The daily backup of the resolver of {operator} needs attention.\n\n"
                  "Last run: {at}\nProblem: {error}\nLast good backup: {lastOk}\n\n"
                  "On the server, /var/log/resolver-backup.log has the message of each run, and \"sudo "
                  "scripts/resolver-backup.sh\" runs one now. You will receive a message when a backup succeeds "
                  "again, and a reminder every 24 hours meanwhile.\n\n"
                  "You receive this message as a server administrator; you can switch alerts off in Options → "
                  "E-mail."),
        "pt-BR": ("Alerta: o backup diário não deu certo",
                  "Olá,\n\n"
                  "O backup diário do Resolver de {operator} precisa de atenção.\n\n"
                  "Última execução: {at}\nProblema: {error}\nÚltimo backup bom: {lastOk}\n\n"
                  "No servidor, /var/log/resolver-backup.log tem a mensagem de cada execução, e \"sudo "
                  "scripts/resolver-backup.sh\" executa um agora. Você receberá uma mensagem quando um backup "
                  "voltar a dar certo, e um lembrete a cada 24 horas enquanto isso.\n\n"
                  "Você recebe esta mensagem como administrador do servidor; pode desligar os alertas em Opções → "
                  "E-mail."),
    },
    "alert-backup-ok": {
        "en-GB": ("Resolved: the daily backup succeeded",
                  "Hello,\n\n"
                  "The backup of the resolver of {operator} succeeded on {at}. The problem had been reported on "
                  "{since}.\n\n"
                  "You receive this message as a server administrator; you can switch alerts off in Options → "
                  "E-mail."),
        "pt-BR": ("Resolvido: o backup diário deu certo",
                  "Olá,\n\n"
                  "O backup do Resolver de {operator} deu certo em {at}. O problema tinha sido avisado em "
                  "{since}.\n\n"
                  "Você recebe esta mensagem como administrador do servidor; pode desligar os alertas em Opções → "
                  "E-mail."),
    },
    "alert-certificate": {
        "en-GB": ("Alert: the certificate of {host} needs renewing",
                  "Hello,\n\n"
                  "The HTTPS certificate of {host}, the address printed in the QR codes of {operator}, expires on "
                  "{expires} ({days} days left), or could not be verified: {error}\n\n"
                  "When it expires, phones refuse to open the scanned links. With Certbot, \"sudo certbot renew\" "
                  "renews it and \"sudo systemctl list-timers | grep certbot\" shows whether automatic renewal "
                  "is scheduled.\n\n"
                  "You receive this message as a server administrator; you can switch alerts off in Options → "
                  "E-mail."),
        "pt-BR": ("Alerta: o certificado de {host} precisa ser renovado",
                  "Olá,\n\n"
                  "O certificado HTTPS de {host}, o endereço impresso nos QR codes de {operator}, vence em "
                  "{expires} (faltam {days} dias), ou não pôde ser verificado: {error}\n\n"
                  "Quando ele vencer, os celulares recusarão abrir os links lidos. Com o Certbot, \"sudo certbot "
                  "renew\" o renova e \"sudo systemctl list-timers | grep certbot\" mostra se a renovação "
                  "automática está agendada.\n\n"
                  "Você recebe esta mensagem como administrador do servidor; pode desligar os alertas em Opções → "
                  "E-mail."),
    },
    "alert-certificate-ok": {
        "en-GB": ("Resolved: the certificate of {host} is valid",
                  "Hello,\n\n"
                  "The HTTPS certificate of {host} is valid until {expires} ({days} days). The problem had been "
                  "reported on {since}.\n\n"
                  "You receive this message as a server administrator; you can switch alerts off in Options → "
                  "E-mail."),
        "pt-BR": ("Resolvido: o certificado de {host} está válido",
                  "Olá,\n\n"
                  "O certificado HTTPS de {host} vale até {expires} ({days} dias). O problema tinha sido avisado "
                  "em {since}.\n\n"
                  "Você recebe esta mensagem como administrador do servidor; pode desligar os alertas em Opções → "
                  "E-mail."),
    },
    "alert-404-spike": {
        "en-GB": ("Alert: many scans of codes nobody registered",
                  "Hello,\n\n"
                  "In the last hour the resolver answered \"code not registered\" (404) {count} times for the "
                  "codes in your reach, against about {usual} in a usual hour. A label may have been printed "
                  "with a code that has no record yet. The codes scanned most:\n\n"
                  "{codes}\n\n"
                  "The portal's Overview lists them with a button to register each one.\n\n"
                  "You receive this message as an administrator; you can switch alerts off in Options → E-mail."),
        "pt-BR": ("Alerta: muitas leituras de códigos sem cadastro",
                  "Olá,\n\n"
                  "Na última hora o Resolver respondeu \"código não cadastrado\" (404) {count} vezes para os "
                  "códigos ao seu alcance, contra cerca de {usual} numa hora comum. Pode ter sido impressa "
                  "uma etiqueta com um código que ainda não tem cadastro. Os códigos mais lidos:\n\n"
                  "{codes}\n\n"
                  "A Visão geral do portal os lista com um botão para cadastrar cada um.\n\n"
                  "Você recebe esta mensagem como administrador; pode desligar os alertas em Opções → E-mail."),
    },
    "alert-log-space": {
        "en-GB": ("Alert: the request log uses {percent} % of its space",
                  "Hello,\n\n"
                  "The log of resolver requests of {operator} uses {used} on disk, {percent} % of the {max} it may "
                  "use (since {since}). When it reaches its limit, the worker deletes the oldest requests, every "
                  "hour, to keep within it.\n\n"
                  "To keep more, raise the limit or free space on the server; to keep less, lower the days in "
                  "Requests → Retention. You will receive another message at each further 5 %.\n\n"
                  "You receive this message as a server administrator; you can switch alerts off in Options → "
                  "E-mail."),
        "pt-BR": ("Alerta: o registro de acessos usa {percent} % do seu espaço",
                  "Olá,\n\n"
                  "O registro de acessos ao Resolver de {operator} ocupa {used} em disco, {percent} % dos {max} "
                  "que pode usar (desde {since}). Ao atingir o limite, o worker apaga os acessos mais antigos, a "
                  "cada hora, para mantê-lo dentro dele.\n\n"
                  "Para guardar mais, aumente o limite ou libere espaço no servidor; para guardar menos, diminua os "
                  "dias em Acessos → Retenção. Você receberá outra mensagem a cada 5 % a mais.\n\n"
                  "Você recebe esta mensagem como administrador do servidor; pode desligar os alertas em Opções → "
                  "E-mail."),
    },
    "alert-log-space-ok": {
        "en-GB": ("Resolved: the request log uses {percent} % of its space",
                  "Hello,\n\n"
                  "The log of resolver requests of {operator} uses {used} on disk, {percent} % of the {max} it may "
                  "use: below the 80 % that had been reported on {since}.\n\n"
                  "You receive this message as a server administrator; you can switch alerts off in Options → "
                  "E-mail."),
        "pt-BR": ("Resolvido: o registro de acessos usa {percent} % do seu espaço",
                  "Olá,\n\n"
                  "O registro de acessos ao Resolver de {operator} ocupa {used} em disco, {percent} % dos {max} "
                  "que pode usar: abaixo dos 80 % avisados em {since}.\n\n"
                  "Você recebe esta mensagem como administrador do servidor; pode desligar os alertas em Opções → "
                  "E-mail."),
    },
    "alert-gcp-table": {
        "en-GB": ("Alert: GS1's GCP length table in use is {days} days old",
                  "Hello,\n\nThe portal of {operator} uses GS1's GCP length table of {date}: {days} days old (reported "
                  "from {max} days; since {since}). GS1 adds company prefixes all the time, so with an old list the EPC "
                  "of a newer prefix and the warnings on the organisations' prefixes may be wrong.\n\nDownload GS1's "
                  "latest list (GCPPrefixFormatList.xml) and upload it in Organisations → GS1 Company Prefix length "
                  "table. You will be reminded every week while the list is this old.\n\nYou receive this message as a "
                  "server administrator; you can switch alerts off in Options → E-mail."),
        "pt-BR": ("Alerta: a tabela de tamanhos de GCP da GS1 em uso tem {days} dias",
                  "Olá,\n\nO portal de {operator} usa a tabela de tamanhos de GCP da GS1 de {date}: {days} dias (o aviso "
                  "começa em {max} dias; desde {since}). A GS1 acrescenta prefixos de empresa o tempo todo; com uma "
                  "lista antiga, o EPC de um prefixo mais novo e os avisos sobre os prefixos das organizações podem "
                  "estar errados.\n\nBaixe a lista mais recente da GS1 (GCPPrefixFormatList.xml) e envie-a em "
                  "Organizações → Tabela de tamanhos do prefixo de empresa GS1. Você será lembrado toda semana enquanto "
                  "a lista estiver assim antiga.\n\nVocê recebe esta mensagem como administrador do servidor; pode "
                  "desligar os alertas em Opções → E-mail."),
    },
    "alert-gcp-table-ok": {
        "en-GB": ("Resolved: GS1's GCP length table is up to date",
                  "Hello,\n\nThe portal of {operator} now uses GS1's GCP length table of {date}, {days} days old. The old "
                  "list had been reported on {since}.\n\nYou receive this message as a server administrator; you can "
                  "switch alerts off in Options → E-mail."),
        "pt-BR": ("Resolvido: a tabela de tamanhos de GCP da GS1 está em dia",
                  "Olá,\n\nO portal de {operator} agora usa a tabela de tamanhos de GCP da GS1 de {date}, com {days} "
                  "dias. A lista antiga tinha sido avisada em {since}.\n\nVocê recebe esta mensagem como administrador do "
                  "servidor; pode desligar os alertas em Opções → E-mail."),
    },
    "alert-journal": {
        "en-GB": ("Alert: {count} broken chain(s) in the audit trail",
                  "Hello,\n\nThe verification of {at} found {count} chain(s) of the audit trail of the portal of {operator} broken (since {since}):\n\n{chains}\n\nAn event was changed, removed or added outside the portal. Open Audit trail → Verify integrity to see each chain, keep the database backups made before that date, and check who can reach the database server and the journal key. You will be reminded every day while a chain is broken.\n\nYou receive this message as a server administrator; you can switch alerts off in Options → E-mail."),
        "pt-BR": ("Alerta: {count} cadeia(s) quebrada(s) na trilha de auditoria",
                  "Olá,\n\nA verificação de {at} encontrou {count} cadeia(s) da trilha de auditoria do portal de {operator} quebrada(s) (desde {since}):\n\n{chains}\n\nUm evento foi alterado, apagado ou acrescentado fora do portal. Abra Auditoria → Verificar integridade para ver cada cadeia, guarde as cópias de segurança do banco de dados feitas antes dessa data e verifique quem tem acesso ao servidor do banco de dados e à chave do diário. Você será lembrado todos os dias enquanto houver uma cadeia quebrada.\n\nVocê recebe esta mensagem como administrador do servidor; pode desligar os alertas em Opções → E-mail."),
    },
    "alert-journal-ok": {
        "en-GB": ("Resolved: every chain of the audit trail is whole",
                  "Hello,\n\nThe verification of {at} found every chain of the audit trail of the portal of {operator} whole. A broken chain had been reported on {since}.\n\nYou receive this message as a server administrator; you can switch alerts off in Options → E-mail."),
        "pt-BR": ("Resolvido: todas as cadeias da trilha de auditoria estão íntegras",
                  "Olá,\n\nA verificação de {at} encontrou íntegras todas as cadeias da trilha de auditoria do portal de {operator}. Uma cadeia quebrada tinha sido avisada em {since}.\n\nVocê recebe esta mensagem como administrador do servidor; pode desligar os alertas em Opções → E-mail."),
    },
    "alert-secrets": {
        "en-GB": ("Alert: an example password of .env.example is in use",
                  "Hello,\n\nThe installation of {operator} still uses a password of .env.example, which is public (since {since}):\n\n{names}\n\nAnyone who can reach the service may use it. MONGO_URI: on the server, \"sudo scripts/rotate-secrets.sh mongo\" changes MongoDB's root password. PORTAL_ADMIN_PASSWORD: sign in as that user and change the password in Options. You will be reminded every week while one is in use.\n\nYou receive this message as a server administrator; you can switch alerts off in Options → E-mail."),
        "pt-BR": ("Alerta: uma senha de exemplo do .env.example está em uso",
                  "Olá,\n\nA instalação de {operator} ainda usa uma senha do .env.example, que é público (desde {since}):\n\n{names}\n\nQualquer pessoa que alcance o serviço pode usá-la. MONGO_URI: no servidor, \"sudo scripts/rotate-secrets.sh mongo\" troca a senha do root do MongoDB. PORTAL_ADMIN_PASSWORD: entre como esse usuário e troque a senha em Opções. Você será lembrado toda semana enquanto uma estiver em uso.\n\nVocê recebe esta mensagem como administrador do servidor; pode desligar os alertas em Opções → E-mail."),
    },
    "alert-secrets-ok": {
        "en-GB": ("Resolved: no example password of .env.example is in use",
                  "Hello,\n\nThe installation of {operator} no longer uses a password of .env.example. One had been reported on {since}.\n\nYou receive this message as a server administrator; you can switch alerts off in Options → E-mail."),
        "pt-BR": ("Resolvido: nenhuma senha de exemplo do .env.example está em uso",
                  "Olá,\n\nA instalação de {operator} não usa mais senhas do .env.example. Uma tinha sido avisada em {since}.\n\nVocê recebe esta mensagem como administrador do servidor; pode desligar os alertas em Opções → E-mail."),
    },
    "alert-hostname": {
        "en-GB": ("Alert: the server's nginx repeats a made-up host name",
                  "Hello,\n\nAsked for {url} under the made-up host name {forged}, the server of {operator} answered with an address on that name (since {since}):\n\n{location}\n\nA cache or a link in between could then send people to any site. On the server, run the installer again (sudo scripts/install.sh): it rewrites the site so that it always redirects to the installation's own name. You will be reminded every week while this lasts.\n\nYou receive this message as a server administrator; you can switch alerts off in Options → E-mail."),
        "pt-BR": ("Alerta: o nginx do servidor repete um nome de host inventado",
                  "Olá,\n\nAo pedir {url} com o nome de host inventado {forged}, o servidor de {operator} respondeu com um endereço nesse nome (desde {since}):\n\n{location}\n\nUm cache ou um link no caminho poderia então mandar as pessoas para qualquer site. No servidor, rode o instalador de novo (sudo scripts/install.sh): ele reescreve o site para que redirecione sempre ao nome da própria instalação. Você será lembrado toda semana enquanto isso durar.\n\nVocê recebe esta mensagem como administrador do servidor; pode desligar os alertas em Opções → E-mail."),
    },
    "alert-hostname-ok": {
        "en-GB": ("Resolved: the server's nginx no longer repeats a made-up host name",
                  "Hello,\n\nThe server of {operator} now answers a request under a made-up host name with the installation's own name. The problem had been reported on {since}.\n\nYou receive this message as a server administrator; you can switch alerts off in Options → E-mail."),
        "pt-BR": ("Resolvido: o nginx do servidor não repete mais um nome de host inventado",
                  "Olá,\n\nO servidor de {operator} agora responde a um pedido com nome de host inventado com o nome da própria instalação. O problema tinha sido avisado em {since}.\n\nVocê recebe esta mensagem como administrador do servidor; pode desligar os alertas em Opções → E-mail."),
    },
    "alert-settings-stale": {
        "en-GB": ("Alert: the resolver cannot read the portal's settings",
                  "Hello,\n\nSince {since} the resolver of {operator} has not been able to read the portal's settings from the database for longer than its limit (RESOLVER_SETTINGS_MAX_AGE_S; 15 minutes unless set). Until it reads them again it sends no code to another resolver (prefix rules and the resolver of last resort) and shows the item's pages without the organisations' brands; it keeps the domains, the strict mode and the request log's retention it read last.\n\nAddress checked: {url}\n\nOn the server, \"docker compose logs --tail=100 web-service\" shows which settings and why (lines \"not read\"). You will receive a message when it reads them again, and a reminder every 24 hours meanwhile.\n\nYou receive this message as a server administrator; you can switch alerts off in Options → E-mail."),
        "pt-BR": ("Alerta: o Resolver não consegue ler as configurações do portal",
                  "Olá,\n\nDesde {since} o Resolver de {operator} não consegue ler as configurações do portal no banco de dados por mais tempo que o seu limite (RESOLVER_SETTINGS_MAX_AGE_S; 15 minutos se não for definido). Até lê-las de novo, ele não envia nenhum código a outro resolver (regras por prefixo e resolver de último recurso) e mostra as páginas dos itens sem as marcas das organizações; mantém os domínios, o modo estrito e a retenção dos acessos que leu por último.\n\nEndereço verificado: {url}\n\nNo servidor, \"docker compose logs --tail=100 web-service\" mostra quais configurações e por quê (linhas \"not read\"). Você receberá uma mensagem quando ele voltar a lê-las, e um lembrete a cada 24 horas enquanto isso.\n\nVocê recebe esta mensagem como administrador do servidor; pode desligar os alertas em Opções → E-mail."),
    },
    "alert-settings-current": {
        "en-GB": ("Resolved: the resolver reads the portal's settings again",
                  "Hello,\n\nThe resolver of {operator} reads the portal's settings again and applies them ({url}). It had reported them unreadable on {since}.\n\nYou receive this message as a server administrator; you can switch alerts off in Options → E-mail."),
        "pt-BR": ("Resolvido: o Resolver voltou a ler as configurações do portal",
                  "Olá,\n\nO Resolver de {operator} voltou a ler as configurações do portal e a aplicá-las ({url}). Ele tinha avisado em {since} que não conseguia lê-las.\n\nVocê recebe esta mensagem como administrador do servidor; pode desligar os alertas em Opções → E-mail."),
    },
    "alert-domain-lapsed": {
        "en-GB": ("Alert: the DNS record that proves {domain} is missing",
                  "Hello,\n\n"
                  "The portal of {operator} has not found the TXT record {record} for {days} days: it was last seen on {seen}. The record proves that you control {domain}.\n\n"
                  "If {domain} is a domain of your QR codes, it is still served but no longer offered for new labels. If it signs people in with single sign-on, it still does. In both cases another organisation of this installation that proves the domain takes it over.\n\n"
                  "If you still use the domain, publish the record again (Domains or Single sign-on shows its value) and click Verify. If you no longer use it, remove it.\n\n"
                  "You receive this message as an administrator; you can switch alerts off in Options → E-mail."),
        "pt-BR": ("Alerta: o registro DNS que comprova {domain} sumiu",
                  "Olá,\n\n"
                  "O portal de {operator} não encontra o registro TXT {record} há {days} dias: ele foi visto pela última vez em {seen}. O registro comprova que vocês controlam {domain}.\n\n"
                  "Se {domain} é um domínio dos seus QR codes, ele continua atendido, mas não é mais oferecido para novas etiquetas. Se ele dá acesso pelo login único, continua dando. Nos dois casos, outra organização desta instalação que comprovar o domínio passa a tê-lo.\n\n"
                  "Se ainda usam o domínio, publique o registro de novo (o valor está em Domínios ou em Login único) e clique em Verificar. Se não o usam mais, remova-o.\n\n"
                  "Você recebe esta mensagem como administrador; pode desligar os alertas em Opções → E-mail."),
    },
    "alert-approval-lapsed": {
        "en-GB": ("Alert: the approval of {domain} for single sign-on has lapsed",
                  "Hello,\n\nThe approval that lets {domain} sign people in to the portal of {operator} with single sign-on was given on {at}, without a DNS record, and has lapsed after {days} days.\n\nPeople with addresses at {domain} can still sign in. But another organisation of this installation that proves the domain now takes it over.\n\nTo keep the domain, publish the TXT record {record} (Single sign-on shows its value) and click Verify: the proof then lasts as long as the record. A server administrator can also approve the domain again. If you no longer use it, remove it.\n\nYou receive this message as an administrator; you can switch alerts off in Options → E-mail."),
        "pt-BR": ("Alerta: a aprovação de {domain} para o login único caducou",
                  "Olá,\n\nA aprovação que permite a {domain} dar acesso ao portal de {operator} pelo login único foi dada em {at}, sem registro DNS, e caducou depois de {days} dias.\n\nQuem tem endereço em {domain} continua entrando. Mas outra organização desta instalação que comprovar o domínio passa a tê-lo.\n\nPara manter o domínio, publique o registro TXT {record} (o valor está em Login único) e clique em Verificar: a comprovação passa a valer enquanto o registro existir. Um administrador do servidor também pode aprovar o domínio de novo. Se não o usam mais, remova-o.\n\nVocê recebe esta mensagem como administrador; pode desligar os alertas em Opções → E-mail."),
    },
    "forwarding-on": {
        "en-GB": ("Codes of prefix {prefix} are now sent to another resolver",
                  "Hello,\n\n"
                  "Since {at}, the resolver of {operator} sends every code whose GS1 Company Prefix starts with {prefix} to {target}: a server administrator set this forwarding rule. It covers these prefixes of {organisation}: {prefixes}.\n\n"
                  "Requests for those codes no longer reach the records you keep in this portal; the records themselves have not changed. If you did not expect this, contact the operator of the portal. The change is in your audit trail.\n\n"
                  "You receive this message as an administrator; you can switch alerts off in Options → E-mail."),
        "pt-BR": ("Os códigos do prefixo {prefix} agora vão para outro resolver",
                  "Olá,\n\n"
                  "Desde {at}, o resolver de {operator} envia a {target} todo código cujo prefixo de empresa GS1 começa com {prefix}: um administrador do servidor definiu essa regra de encaminhamento. Ela abrange estes prefixos de {organisation}: {prefixes}.\n\n"
                  "As requisições desses códigos não chegam mais aos registros que vocês mantêm neste portal; os registros em si não mudaram. Se vocês não esperavam por isso, procurem o operador do portal. A mudança está na sua trilha de auditoria.\n\n"
                  "Você recebe esta mensagem como administrador; pode desligar os alertas em Opções → E-mail."),
    },
    "forwarding-off": {
        "en-GB": ("Codes of prefix {prefix} are no longer sent to another resolver",
                  "Hello,\n\n"
                  "Since {at}, the resolver of {operator} no longer sends codes whose GS1 Company Prefix starts with {prefix} to {target}: a server administrator switched off or removed the forwarding rule. It covered these prefixes of {organisation}: {prefixes}.\n\n"
                  "Unless another rule covers them, requests for those codes are answered again from the records you keep in this portal: check that they are up to date. The change is in your audit trail.\n\n"
                  "You receive this message as an administrator; you can switch alerts off in Options → E-mail."),
        "pt-BR": ("Os códigos do prefixo {prefix} não vão mais para outro resolver",
                  "Olá,\n\n"
                  "Desde {at}, o resolver de {operator} não envia mais a {target} os códigos cujo prefixo de empresa GS1 começa com {prefix}: um administrador do servidor desligou ou removeu a regra de encaminhamento. Ela abrangia estes prefixos de {organisation}: {prefixes}.\n\n"
                  "Salvo se outra regra os abranger, as requisições desses códigos voltam a ser respondidas pelos registros que vocês mantêm neste portal: confira se estão atualizados. A mudança está na sua trilha de auditoria.\n\n"
                  "Você recebe esta mensagem como administrador; pode desligar os alertas em Opções → E-mail."),
    },
    "forwarding-covered": {
        "en-GB": ("A forwarding rule sends codes of prefix {prefix} to another resolver",
                  "Hello,\n\n"
                  "On {at}, a server administrator of {operator} gave {organisation} these GS1 Company Prefixes: {prefixes}. A forwarding rule already sends every code whose GS1 Company Prefix starts with {prefix} to {target}.\n\n"
                  "Requests for those codes do not reach the records you keep in this portal: while the rule is on, what you save for them is not what a scan finds. If you did not expect this, contact the operator of the portal. The change is in your audit trail.\n\n"
                  "You receive this message as an administrator; you can switch alerts off in Options → E-mail."),
        "pt-BR": ("Uma regra de encaminhamento envia os códigos do prefixo {prefix} a outro resolver",
                  "Olá,\n\n"
                  "Em {at}, um administrador do servidor de {operator} deu a {organisation} estes prefixos de empresa GS1: {prefixes}. Uma regra de encaminhamento já envia a {target} todo código cujo prefixo de empresa GS1 começa com {prefix}.\n\n"
                  "As requisições desses códigos não chegam aos registros que vocês mantêm neste portal: enquanto a regra estiver ligada, o que vocês salvarem para eles não é o que a leitura encontra. Se vocês não esperavam por isso, procurem o operador do portal. A mudança está na sua trilha de auditoria.\n\n"
                  "Você recebe esta mensagem como administrador; pode desligar os alertas em Opções → E-mail."),
    },
    "support-open": {
        "en-GB": ("Support access to the data of {organisation} was opened",
                  "Hello,\n\n"
                  "On {at}, {admin}, a server administrator of {operator}, opened support access to the data of {organisation} in the portal, with this reason:\n\n"
                  "{reason}\n\n"
                  "Support access is read only: the administrator sees your organisation's data as a reader does and can export it, but cannot change anything. It ends when the administrator closes it or signs out, which is recorded too. If you did not expect it, contact the operator of the portal. The access is in your audit trail.\n\n"
                  "You receive this message as an administrator; you can switch alerts off in Options → E-mail."),
        "pt-BR": ("Foi aberto um acesso de suporte aos dados de {organisation}",
                  "Olá,\n\n"
                  "Em {at}, {admin}, administrador do servidor de {operator}, abriu um acesso de suporte aos dados de {organisation} no portal, com este motivo:\n\n"
                  "{reason}\n\n"
                  "O acesso de suporte é somente leitura: o administrador vê os dados da sua organização como um leitor os vê e pode exportá-los, mas não pode alterar nada. Ele termina quando o administrador o encerra ou sai do portal, o que também fica registrado. Se vocês não esperavam por isso, procurem o operador do portal. O acesso está na sua trilha de auditoria.\n\n"
                  "Você recebe esta mensagem como administrador; pode desligar os alertas em Opções → E-mail."),
    },
    "second-factor-on": {
        "en-GB": ("Two-step verification was turned on",
                  "Hello,\n\nTwo-step verification was turned on for the user {user} in the link management portal on {when} (UTC). From now on, signing in with the password also asks for a code from the authenticator app. Every other open session of the account was ended.\n\nIf it was you, keep the recovery codes in a safe place. If it was not, change your password at once and tell your administrator."),
        "pt-BR": ("A verificação em duas etapas foi ativada",
                  "Olá,\n\nA verificação em duas etapas foi ativada para o usuário {user} no portal de gestão de links em {when} (UTC). A partir de agora, a entrada com senha também pede um código do aplicativo autenticador. Todas as outras sessões abertas da conta foram encerradas.\n\nSe foi você, guarde os códigos de recuperação num lugar seguro. Se não foi, troque a sua senha imediatamente e avise o seu administrador."),
    },
    "second-factor-off": {
        "en-GB": ("Two-step verification was turned off",
                  "Hello,\n\nTwo-step verification was turned off for the user {user} in the link management portal on {when} (UTC), by {by}. Signing in with the password no longer asks for a code; if it is required of your account, the portal will ask you to set it up again at your next sign-in. Every session of the account opened before was ended when an administrator did it.\n\nIf you did not expect this, change your password at once and tell your administrator."),
        "pt-BR": ("A verificação em duas etapas foi desativada",
                  "Olá,\n\nA verificação em duas etapas foi desativada para o usuário {user} no portal de gestão de links em {when} (UTC), por {by}. A entrada com senha não pede mais um código; se ela for exigida da sua conta, o portal pedirá que você a configure de novo na próxima entrada. Quando um administrador a desativa, todas as sessões da conta abertas antes são encerradas.\n\nSe você não esperava isso, troque a sua senha imediatamente e avise o seu administrador."),
    },
    "recovery-code-used": {
        "en-GB": ("A recovery code was used to sign in",
                  "Hello,\n\nThe user {user} signed in to the link management portal on {when} (UTC) with a recovery code instead of a code from the authenticator app. Each recovery code works once; {left} remain.\n\nIf you lost your phone, set up two-step verification again in Options. If it was not you, change your password at once and tell your administrator."),
        "pt-BR": ("Um código de recuperação foi usado para entrar",
                  "Olá,\n\nO usuário {user} entrou no portal de gestão de links em {when} (UTC) com um código de recuperação no lugar de um código do aplicativo autenticador. Cada código de recuperação funciona uma vez; restam {left}.\n\nSe você perdeu o celular, configure de novo a verificação em duas etapas em Opções. Se não foi você, troque a sua senha imediatamente e avise o seu administrador."),
    },
    "safety-link-changed": {
        "en-GB": ("A safety-critical link was changed: {record}",
                  "Hello,\n\nOn {at} (UTC), {by} saved the record {record} in the link management portal, changing its safety-critical links (recall status, safety information, patient leaflet, summary of product characteristics or instructions for use):\n\n{changes}\n\n+ added, − removed, ~ changed (before → after). If the change was not expected, open the record in the portal and check it; its history keeps every version.\n\nYou receive this message as an administrator; you can switch alerts off in Options → E-mail."),
        "pt-BR": ("Um link crítico foi alterado: {record}",
                  "Olá,\n\nEm {at} (UTC), {by} salvou o registro {record} no portal de gestão de links, alterando os seus links críticos (status de recall, informações de segurança, bula do paciente, resumo das características do produto ou instruções de uso):\n\n{changes}\n\n+ incluído, − removido, ~ alterado (antes → depois). Se a mudança não era esperada, abra o registro no portal e confira; o histórico guarda todas as versões.\n\nVocê recebe esta mensagem como administrador; pode desligar os alertas em Opções → E-mail."),
    },
    "safety-links-imported": {
        "en-GB": ("An import changed safety-critical links of {count} records",
                  "Hello,\n\nAn import by {by}, finished on {at} (UTC), changed the safety-critical links of {count} records in the link management portal:\n\n{changes}\n\n+ added, − removed, ~ changed (before → after). If these changes were not expected, check the records in the portal; their history keeps every version.\n\nYou receive this message as an administrator; you can switch alerts off in Options → E-mail."),
        "pt-BR": ("Uma importação alterou links críticos de {count} registros",
                  "Olá,\n\nUma importação feita por {by}, concluída em {at} (UTC), alterou os links críticos de {count} registros no portal de gestão de links:\n\n{changes}\n\n+ incluído, − removido, ~ alterado (antes → depois). Se essas mudanças não eram esperadas, confira os registros no portal; o histórico guarda todas as versões.\n\nVocê recebe esta mensagem como administrador; pode desligar os alertas em Opções → E-mail."),
    },
    "alert-safety-links": {
        "en-GB": ("Alert: {count} safety-critical links do not answer",
                  "Hello,\n\nThe scheduled checks of the link management portal found {count} addresses of safety-critical links (recall status, safety information, patient leaflet, summary of product characteristics or instructions for use) that failed twice in a row, the first time since {since}:\n\n{links}\n\nA patient who scans these codes may not reach the information. Check the sites, or correct the records in the portal. You will receive a message when every address answers again.\n\nYou receive this message as an administrator; you can switch alerts off in Options → E-mail."),
        "pt-BR": ("Alerta: {count} links críticos não respondem",
                  "Olá,\n\nAs verificações agendadas do portal de gestão de links encontraram {count} endereços de links críticos (status de recall, informações de segurança, bula do paciente, resumo das características do produto ou instruções de uso) que falharam duas vezes seguidas, a primeira desde {since}:\n\n{links}\n\nUm paciente que leia esses códigos pode não chegar à informação. Confira os sites, ou corrija os registros no portal. Você receberá uma mensagem quando todos os endereços voltarem a responder.\n\nVocê recebe esta mensagem como administrador; pode desligar os alertas em Opções → E-mail."),
    },
    "alert-safety-links-ok": {
        "en-GB": ("Resolved: every safety-critical link answers again",
                  "Hello,\n\nThe scheduled checks of the link management portal found every address of the safety-critical links answering again. The alert had lasted since {since}.\n\nYou receive this message as an administrator; you can switch alerts off in Options → E-mail."),
        "pt-BR": ("Resolvido: todos os links críticos voltaram a responder",
                  "Olá,\n\nAs verificações agendadas do portal de gestão de links encontraram todos os endereços dos links críticos respondendo de novo. O alerta durava desde {since}.\n\nVocê recebe esta mensagem como administrador; pode desligar os alertas em Opções → E-mail."),
    },
    "alert-recall-walkup": {
        "en-GB": ("Alert: {count} requests for the recall status answered by a less specific record",
                  "Hello,\n\nIn the last 24 hours, {count} requests for the recall status (gs1:recallStatus) of your organisation's codes were answered by a less specific record than the one asked for — for example, a batch without a record of its own answered by the product's recall link. Whoever scanned these codes may have received the recall status of another batch. The alert started on {since}:\n\n{codes}\n\nIn brackets, how many requests; after the arrow, the record that answered (* a serial number, which the request log does not keep). If one of these batches is recalled, save a record for it with its own recall status link; if not, check that the product's link holds for every batch. The strict mode, on the Resolution tab of the organisation's page, answers such requests with 404 instead of another record. You will receive a reminder each day while there are such requests, and a message when a day passes without any.\n\nYou receive this message as an administrator; you can switch alerts off in Options → E-mail."),
        "pt-BR": ("Alerta: {count} pedidos de status de recall respondidos por um registro menos específico",
                  "Olá,\n\nNas últimas 24 horas, {count} pedidos de status de recall (gs1:recallStatus) de códigos da sua organização foram respondidos por um registro menos específico que o pedido — por exemplo, um lote sem registro próprio respondido pelo link de recall do produto. Quem leu esses códigos pode ter recebido o status de recall de outro lote. O alerta começou em {since}:\n\n{codes}\n\nEntre parênteses, quantos pedidos; depois da seta, o registro que respondeu (* um número de série, que o registro de acessos não guarda). Se um desses lotes está em recall, cadastre um registro para ele com o seu próprio link de status de recall; se não, confira se o link do produto vale para todos os lotes. O modo estrito, na aba Resolução da página da organização, faz esses pedidos receberem 404 em vez de outro registro. Você receberá um lembrete por dia enquanto houver pedidos assim, e uma mensagem quando um dia passar sem nenhum.\n\nVocê recebe esta mensagem como administrador; pode desligar os alertas em Opções → E-mail."),
    },
    "alert-recall-walkup-ok": {
        "en-GB": ("Resolved: no request for the recall status answered by a less specific record",
                  "Hello,\n\nThe daily check of the link management portal found no request for the recall status of your organisation's codes answered by a less specific record in the last 24 hours. The alert had lasted since {since}.\n\nYou receive this message as an administrator; you can switch alerts off in Options → E-mail."),
        "pt-BR": ("Resolvido: nenhum pedido de status de recall respondido por um registro menos específico",
                  "Olá,\n\nA verificação diária do portal de gestão de links não encontrou, nas últimas 24 horas, pedidos de status de recall de códigos da sua organização respondidos por um registro menos específico. O alerta durava desde {since}.\n\nVocê recebe esta mensagem como administrador; pode desligar os alertas em Opções → E-mail."),
    },
    "approval-requested": {
        "en-GB": ("A change of safety-critical links waits for your approval: {record}",
                  "Hello,\n\n{by} changed the safety-critical links (recall status, safety information, patient leaflet, summary of product characteristics or instructions for use) of the record {record} in the link management portal. Your organisation asks for the approval of a second person before such a change takes effect:\n\n{changes}\n\n+ added, − removed, ~ changed (before → after). Nothing changes for whoever scans the code until another editor or administrator approves it. Approve or reject it on the Approvals screen; it expires on {expires}:\n\n{link}\n\nYou receive this message as an editor or administrator who can approve it."),
        "pt-BR": ("Uma mudança em links críticos aguarda a sua aprovação: {record}",
                  "Olá,\n\n{by} alterou os links críticos (status de recall, informações de segurança, bula do paciente, resumo das características do produto ou instruções de uso) do registro {record} no portal de gestão de links. A sua organização exige a aprovação de uma segunda pessoa antes que uma mudança dessas valha:\n\n{changes}\n\n+ incluído, − removido, ~ alterado (antes → depois). Nada muda para quem lê o código até que outro editor ou administrador aprove. Aprove ou rejeite na tela Aprovações; a mudança expira em {expires}:\n\n{link}\n\nVocê recebe esta mensagem como editor ou administrador que pode aprová-la."),
    },
    "approval-approved": {
        "en-GB": ("Your change was approved: {record}",
                  "Hello,\n\nThe change of safety-critical links of the record {record} that you sent on {created} (UTC) was approved by {by} on {at} (UTC) and now takes effect:\n\n{changes}\n\n+ added, − removed, ~ changed (before → after)."),
        "pt-BR": ("A sua mudança foi aprovada: {record}",
                  "Olá,\n\nA mudança nos links críticos do registro {record} que você enviou em {created} (UTC) foi aprovada por {by} em {at} (UTC) e passa a valer agora:\n\n{changes}\n\n+ incluído, − removido, ~ alterado (antes → depois)."),
    },
    "approval-rejected": {
        "en-GB": ("Your change was rejected: {record}",
                  "Hello,\n\nThe change of safety-critical links of the record {record} that you sent on {created} (UTC) was rejected by {by} on {at} (UTC). Nothing in the record changed.\n\n{changes}\n\nReason: {reason}\n\n+ added, − removed, ~ changed (before → after). Talk to {by} if you need to, and send the change again if it is still needed."),
        "pt-BR": ("A sua mudança foi rejeitada: {record}",
                  "Olá,\n\nA mudança nos links críticos do registro {record} que você enviou em {created} (UTC) foi rejeitada por {by} em {at} (UTC). Nada no registro foi alterado.\n\n{changes}\n\nMotivo: {reason}\n\n+ incluído, − removido, ~ alterado (antes → depois). Converse com {by} se precisar e envie a mudança de novo se ela ainda for necessária."),
    },
    "approval-expired": {
        "en-GB": ("Your change expired without approval: {record}",
                  "Hello,\n\nThe change of safety-critical links of the record {record} that you sent on {created} (UTC) was not approved within 7 days and expired on {at} (UTC). Nothing in the record changed.\n\n{changes}\n\n+ added, − removed, ~ changed (before → after). Send the change again if it is still needed, and ask another editor or administrator to approve it."),
        "pt-BR": ("A sua mudança expirou sem aprovação: {record}",
                  "Olá,\n\nA mudança nos links críticos do registro {record} que você enviou em {created} (UTC) não foi aprovada em 7 dias e expirou em {at} (UTC). Nada no registro foi alterado.\n\n{changes}\n\n+ incluído, − removido, ~ alterado (antes → depois). Envie a mudança de novo se ela ainda for necessária e peça a outro editor ou administrador que a aprove."),
    },
    "approval-conflict": {
        "en-GB": ("Your change could not be approved: {record}",
                  "Hello,\n\nThe change of safety-critical links of the record {record} that you sent on {created} (UTC) could not be written when {by} approved it on {at} (UTC): the record had changed since you opened it. The change was discarded and nothing in the record changed.\n\n{changes}\n\n+ added, − removed, ~ changed (before → after). Open the record again in the portal and send the change once more if it is still needed."),
        "pt-BR": ("A sua mudança não pôde ser aprovada: {record}",
                  "Olá,\n\nA mudança nos links críticos do registro {record} que você enviou em {created} (UTC) não pôde ser gravada quando {by} a aprovou em {at} (UTC): o registro tinha mudado desde que você o abriu. A mudança foi descartada e nada no registro foi alterado.\n\n{changes}\n\n+ incluído, − removido, ~ alterado (antes → depois). Abra o registro de novo no portal e envie a mudança outra vez se ela ainda for necessária."),
    },
    "test": {
        "en-GB": ("Test message from the link management portal",
                  "Hello,\n\n"
                  "This is a test message sent on {when} (UTC) to check the portal's e-mail settings. If you can "
                  "read it, the relay accepted the message and delivered it."),
        "pt-BR": ("Mensagem de teste do portal de gestão de links",
                  "Olá,\n\n"
                  "Esta é uma mensagem de teste enviada em {when} (UTC) para conferir as configurações de e-mail do "
                  "portal. Se você consegue lê-la, o relay aceitou a mensagem e a entregou."),
    },
}


# The other languages, kept apart so this file stays readable
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "mail_languages.json"), encoding="utf-8") as _fh:
    for _lang, _texts in json.load(_fh).items():
        SIGNATURE[_lang] = _texts["signature"]
        for _name, (_subject, _body) in _texts["texts"].items():
            TEXTS[_name][_lang] = (_subject, _body)
        LANGUAGES += (_lang,)


class _Defaults(dict):
    """format_map dictionary that leaves an unknown placeholder visible instead of failing."""

    def __missing__(self, key):
        return "{" + key + "}"


def placeholders(text: str) -> set[str]:
    """The {names} a text uses."""
    return {name for _, name, _, _ in string.Formatter().parse(text) if name}


def language(value) -> str:
    """One of LANGUAGES: the value when supported, the same language of another region ("pt" → pt-BR), else the
    default."""
    text = str(value or "").strip()
    if text in LANGUAGES:
        return text
    base = text.split("-")[0].lower()
    return next((lang for lang in LANGUAGES if lang.split("-")[0].lower() == base), DEFAULT_LANGUAGE) if base \
        else DEFAULT_LANGUAGE


_URL = re.compile(r"https?://[^\s<>\"]+")


def _html(text: str) -> str:
    """The HTML alternative of a plain text: escaped, one paragraph per block, addresses made clickable."""
    blocks = []
    for block in text.split("\n\n"):
        escaped = html.escape(block)
        linked = _URL.sub(lambda m: f'<a href="{m.group(0)}">{m.group(0)}</a>', escaped)
        blocks.append("<p>" + linked.replace("\n", "<br>\n") + "</p>")
    return ("<!doctype html>\n<html><body style=\"font-family: Arial, Helvetica, sans-serif; font-size: 15px; "
            "line-height: 1.5; color: #1a1a1a\">\n" + "\n".join(blocks) + "\n</body></html>\n")


def compose(template: str, lang: str, **params) -> tuple[str, str, str]:
    """(subject, plain text, HTML) of a message in a language, with its placeholders and the signature filled."""
    lang = language(lang)
    subject, body = TEXTS[template][lang]
    values = _Defaults({k: "" if v is None else str(v) for k, v in params.items()})
    text = body.format_map(values) + "\n\n" + SIGNATURE[lang].format_map(values)
    return subject.format_map(values), text, _html(text)
