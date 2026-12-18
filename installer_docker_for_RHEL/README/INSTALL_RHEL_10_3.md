# Installazione uSS su Red Hat Enterprise Linux 10.3

Questa procedura installa la Suite completa uSS su una macchina RHEL 10.3
nuova, dedicata e raggiungibile in rete. È pensata per la variante
`installer_docker_for_RHEL` pubblicata nel repository `hypernode_deploy`.

> Attenzione: l'installazione crea container, volumi Docker, configurazioni e
> credenziali locali. Eseguire i comandi come `root` o con `sudo`. Non usare
> una macchina Docker che ospita applicazioni non correlate.

## 1. Dati da raccogliere prima di iniziare

Predisporre questi valori:

- indirizzo IP LAN statico del server;
- subnet LAN autorizzata ad accedere al servizio;
- nome interno del server e timezone;
- URL del provider di licenza, DNS e certificati, se previsti dal deployment;
- credenziali Docker Registry, se le immagini non sono pubbliche;
- branch Git contenente `installer_docker_for_RHEL` (ad esempio
  `for_er_test`);
- tre directory dati dedicate per recording, snapshot e storage.

La guida usa queste directory sul filesystem `/home`:

```text
/home/uss-data/recording
/home/uss-data/snapshot
/home/uss-data/storage
```

`/home` deve essere un filesystem persistente con spazio adeguato alla
retention desiderata. Non usare `/`, una directory temporanea, NFS non
qualificato oppure la stessa directory per due servizi.

Definire inoltre le quote applicative per recording, snapshot e storage in
base allo spazio realmente disponibile sul filesystem dati. I parametri
`--recording-max-disk`, `--snapshot-max-disk` e `--storage-max-disk` sono in
Kbytes: `100000000` equivale a circa 100 GB decimali. Il default dello script
è `10000000` (circa 10 GB) e non viene richiesto interattivamente; non lasciare
il default senza averlo valutato rispetto al disco disponibile e alla retention
necessaria.

## 2. Preparare RHEL 10.3

Registrare il server Red Hat e verificare che BaseOS e AppStream siano
disponibili. Sono necessari accesso HTTPS a GitHub e ai registry Docker.

```bash
subscription-manager status
dnf repolist --enabled
curl -I --connect-timeout 10 https://raw.githubusercontent.com
```

Verificare SELinux: deve restare in modalità `Enforcing`.

```bash
getenforce
```

Risultato atteso:

```text
Enforcing
```

Non disabilitare SELinux: i compose RHEL assegnano l'etichetta corretta ai
bind mount dati tramite `selinux: Z`.

### Dipendenze host e Docker già installato

Quando Docker non è presente, `installer.sh` installa automaticamente Docker
Engine, Docker Compose v2 e le dipendenze RHEL seguenti:

```text
curl python3 jq util-linux cronie bind-utils
```

L'attuale controllo viene eseguito nel percorso di installazione Docker. Se
Docker è già presente ma una delle dipendenze sopra manca, installarla prima di
avviare l'installer:

```bash
dnf -y install curl python3 jq util-linux cronie bind-utils
```

Verificare il risultato:

```bash
for command in docker curl python3 jq findmnt findfs blkid crontab host firewall-cmd; do
  printf '%-14s' "$command"
  command -v "$command" || echo ' MISSING'
done

docker compose version
systemctl is-active docker
```

`util-linux` fornisce `findmnt`, `findfs` e `blkid`; `cronie` fornisce
`crontab`; `bind-utils` fornisce `host`. Questi strumenti sono usati da
Storage Guard, health check e pianificazione update.

## 3. Pubblicare e verificare il branch di deployment

La cartella deve essere stata inclusa in un branch Git remoto. Dalla macchina
RHEL verificare almeno il compose server:

```bash
export DEPLOY_BRANCH=for_er_test

curl -fsSI \
  "https://raw.githubusercontent.com/Arteco-Global/hypernode_deploy/${DEPLOY_BRANCH}/installer_docker_for_RHEL/composes/server/docker-compose.yaml"
```

Il comando deve restituire `HTTP/2 200` oppure `HTTP/1.1 200`.

## 4. Trasferire l'installer sulla RHEL

Dal computer di amministrazione, nella root del repository:

```bash
scp -r installer_docker_for_RHEL root@SERVER_IP:/root/
```

Sostituire `SERVER_IP` con l'indirizzo LAN della RHEL. Sulla RHEL:

```bash
cd /root/installer_docker_for_RHEL
chmod +x installer.sh
```

## 5. Preparare lo spazio dati

Creare le tre directory dati, senza condividerle con altri container:

```bash
install -d -m 0750 \
  /home/uss-data/recording \
  /home/uss-data/snapshot \
  /home/uss-data/storage

findmnt -T /home/uss-data/recording
df -hT /home
```

Con SELinux enforcing Docker applicherà una label privata (`Z`) a queste
directory al primo avvio. È previsto. Non rilabelare manualmente `/home`.

## 6. Installare la Suite completa

L'installer installa Docker Engine, Buildx e Docker Compose v2 se non sono già
presenti; abilita inoltre il demone Docker. Per una prima installazione usare
la modalità interattiva:

```bash
cd /root/installer_docker_for_RHEL

./installer.sh \
  --deploy-branch for_er_test \
  --recording-path /home/uss-data/recording \
  --recording-max-disk 100000000 \
  --snapshot-path /home/uss-data/snapshot \
  --snapshot-max-disk 100000000 \
  --storage-path /home/uss-data/storage \
  --storage-max-disk 100000000
```

L'esempio assegna 100 GB a ciascuna quota. Adattare ogni valore alla capacità
effettivamente disponibile, tenendo margine per il sistema operativo, Docker,
database e crescita imprevista dei dati. Non configurare quote la cui somma
superi lo spazio disponibile del filesystem che ospita le directory dati.

Nel menu selezionare:

```text
1. Suite
```

Non selezionare `99` su un sistema in uso: è l'opzione distruttiva di pulizia
container e database.

Per un deploy parametrizzato, oltre ai percorsi dati si possono specificare,
quando disponibili, i parametri seguenti:

```bash
--port 443 \
--tag latest \
--timezone Europe/Rome \
--internal-name "NOME_SERVER" \
--server-ip "SERVER_IP" \
--certificate-provider-url "https://CERT_PROVIDER" \
--dns-provider-url "https://DNS_PROVIDER" \
--license-provider-url "https://LICENSE_PROVIDER"
```

Impostare credenziali database e RabbitMQ non predefinite per un'installazione
di produzione. Evitare di incollarle nella cronologia shell: usare variabili
temporanee o il metodo di gestione segreti adottato dal team.

## 7. Agent K e Storage Guard

Durante l'installazione vengono configurati entrambi:

- **Storage Guard** è un componente host che verifica il filesystem dati prima
  di consentire l'avvio di recording e snapshot. Non va disabilitato.
- **Agent K** è un watchdog containerizzato che monitora la Suite e può
  coordinare restart automatici.

L'immagine Agent K deve esporre la label:

```text
com.arteco.storage-guard-client=1
```

L'installer verifica questa label e rifiuta l'immagine se manca, per evitare
che una versione non compatibile riavvii direttamente recording o snapshot
quando il filesystem dati non è disponibile. Verificarla prima
dell'installazione:

```bash
docker pull artecoglobalcompany/agent-k:AST-7315
docker image inspect \
  -f '{{index .Config.Labels "com.arteco.storage-guard-client"}}' \
  artecoglobalcompany/agent-k:AST-7315
```

Il comando deve restituire `1`. Per usare un tag differente, sostituirlo sia
nel comando di verifica sia in `AGENT_K_TAG` al momento dell'installazione.

## 8. Configurare il firewall

I compose pubblicano anche porte tecniche (`27017`, `5672`, `5500` e `8181`).
Non esporle indiscriminatamente. Per l'accesso utente normale è sufficiente
consentire HTTPS sulla porta configurata, normalmente `443`, soltanto dalla
LAN autorizzata.

Esempio per la subnet `192.168.0.0/20`:

```bash
firewall-cmd --permanent \
  --add-rich-rule='rule family="ipv4" source address="192.168.0.0/20" port port="443" protocol="tcp" accept'

firewall-cmd --reload
firewall-cmd --list-rich-rules
```

Aprire `5500/tcp`, `8181/tcp`, `5672/tcp` o `27017/tcp` solo se un requisito
documentato lo richiede e limitarle a sorgenti fidate.

## 9. Verifica post-installazione

Attendere che i servizi raggiungano lo stato `healthy` o `Up`:

```bash
docker ps --format 'table {{.Names}}\t{{.Status}}\t{{.Image}}'
docker compose -f /root/installer_docker_for_RHEL/agent-k/compose.yml ps
python3 /etc/.hypernode/storage-guard/guard.py check
```

Verificare i log in caso di errore:

```bash
docker logs --tail 200 portbroker
docker logs --tail 200 webserver
docker logs --tail 200 agent-k
```

Da un client autorizzato in LAN:

```bash
curl -kI https://SERVER_IP/
```

Se l'interfaccia non è raggiungibile, verificare prima il firewall, poi il
container `portbroker` e infine i log.

## 10. Aggiornamenti

Usare sempre lo stesso branch usato in installazione:

```bash
cd /root/installer_docker_for_RHEL
./native_update.sh --deploy-branch for_er_test
```

Prima di un update in produzione eseguire un backup dei volumi Docker e delle
directory `/home/uss-data`. Non usare l'opzione di pulizia dell'installer come
metodo di aggiornamento.

## 11. Pulizia di un tentativo non produttivo

Questa sezione cancella dati. Usarla soltanto per un ambiente di test appena
creato e dopo aver verificato che l'host non contenga altri servizi Docker.

```bash
docker ps -a --format 'table {{.Names}}\t{{.Status}}\t{{.Image}}'
docker volume ls
```

Rimuovere soltanto container e volumi identificati come uSS; non eseguire
comandi generici di cancellazione su un host condiviso.

## 12. Checklist finale

- [ ] RHEL 10.3 registrata e aggiornata.
- [ ] SELinux `Enforcing`.
- [ ] Branch RHEL pubblicato e URL raw GitHub verificato.
- [ ] `/home/uss-data` su filesystem persistente con capacità sufficiente.
- [ ] Docker e Compose v2 funzionanti.
- [ ] Suite, Agent K e Storage Guard verificati.
- [ ] Firewall limitato alla LAN e alle sole porte necessarie.
- [ ] Backup configurato prima della messa in produzione.
