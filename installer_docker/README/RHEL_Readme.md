# Rilascio di uSS su RHEL

> Guida rapida per generare, distribuire e avviare il Compose di uSS su Red Hat
> Enterprise Linux (RHEL).

## In breve

| Configurazione | Valore da usare |
| --- | --- |
| Compose Creator | [Apri il tool](https://arteco-global.github.io/hypernode_compose_creator/) |
| Branch di deploy | `main` |
| Tag immagini | `latest` |
| Porta pubblica richiesta | `443` |

## Prerequisiti host

Prima di procedere, verificare che la macchina disponga di:

- RHEL o Oracle Linux;
- Docker Engine attivo;
- Docker Compose v2;
- indirizzo IP statico, preferibilmente configurato prima del deploy;
- `chronyd` o NTP attivo, con timezone corretta;
- DNS funzionante e accesso a Docker Hub;
- accesso dalla rete host alla rete delle telecamere per i servizi `camera` e
  `metadata`;
- spazio libero sufficiente per immagini, volumi e log dei container.

## 1. Generare il Compose

Nel [uSS Compose Creator](https://arteco-global.github.io/hypernode_compose_creator/) configurare i seguenti campi.

### Deploy

- Selezionare il branch necessario (di default `main`) e il tag `latest`.
- Impostare nome server, fuso orario e porta SSL. La porta SSL non può essere
  modificata in seguito.
- Lasciare il `machine-id` predefinito. Cambiarlo solo per una nuova istanza
  esterna, ad esempio storage o recording: ogni istanza deve avere un ID unico.

### Connection

Modificare esclusivamente **Server IP**, inserendo l'indirizzo IP locale del
server. Non modificare gli altri parametri di connessione.

Le credenziali di RabbitMQ e MongoDB possono essere modificate solo se vengono
salvate prima della modifica.

### Volumes

Configurare i volumi in base allo spazio necessario per registrazioni e
snapshot. I servizi `recording` e `snapshot` richiedono bind mount dedicati.

> **Importante:** avviare `recording` e `snapshot` solo dopo che i dischi dati
> sono disponibili a livello di sistema operativo.

> **Nota systemd:** per `recording` e `camera` l'avvio sarà gestito da unità
> systemd dedicate. `recording` deve attendere il mount del disco dati; `camera`
> deve attendere la disponibilità della rete delle telecamere. Evitare l'avvio
> manuale dei due container con `docker compose up`.

Prima dell'avvio verificare il mount dati anche dopo un reboot. Un bind mount
con `create_host_path: true` può creare una directory locale se il disco non è
montato: non usarlo come sostituto della verifica del mount o delle dipendenze
systemd. Verificare inoltre che le unità dedicate a `recording` e `camera` siano
presenti e abilitate.

Esempio di bind mount per le registrazioni:

```yaml
volumes:
  - type: bind
    source: /opt/recordings
    target: /recording_files
    bind:
      create_host_path: true
      selinux: Z
```

Usare o rimuovere `selinux: Z` in base alla policy SELinux dell'host. Se due
container scrivono sullo stesso disco, l'etichetta `Z` può causare incompatibilità.

### License

Compilare i campi con i dati della licenza. La licenza non è obbligatoria in
questa fase e può essere modificata successivamente dal Configurator.

## 2. Distribuire e autenticare l'host

1. Salvare il file Compose generato sulla macchina host.
2. Autenticarsi a Docker Hub per scaricare le immagini private:

   ```bash
   printf '%s' 'TOKEN_GITHUB_FORNITO' | \
     docker login -u artecoglobalcompany --password-stdin
   ```

Il Compose generato contiene configurazione operativa e può includere
credenziali. Conservarlo in un percorso protetto e non pubblicarlo in ticket,
chat o repository. Annotare branch e tag immagini usati per il deploy: sono
necessari per ripetere un'installazione o effettuare rollback. Dopo il primo
accesso modificare le credenziali iniziali dell'applicazione e non usare in
produzione i valori di fallback previsti dalle compose.

## Volumi persistenti

| Volume | Container | Destinazione nel container |
| --- | --- | --- |
| `mongodb_data` | `database` | `/data/db` |
| `mongodb_config` | `database` | `/data/configdb` |
| `rabbitmq_data` | `messagebroker` | `/var/lib/rabbitmq` |
| `gateway_config` | `gateway` | `/data/gateway` |
| `coretrust_config` | `coretrust` | `/data/coretrust` |
| `arteco_exports` | `export` | `/home/node/arteco-export-service/exports` |
| `hypernode_security_shared_files` | `coretrust`, `portbroker` | `/ssl` |

### Indicazioni per backup e recupero

- **MongoDB:** `mongodb_data` e `mongodb_config` contengono dati persistenti;
  includerli nel piano di backup.
- **RabbitMQ:** `rabbitmq_data` può essere rigenerato dopo un riavvio.
- **Gateway:** `gateway_config` contiene i backup periodici della configurazione
  del server; è consigliato includerlo nel backup.
- **Export:** `arteco_exports` contiene i file video esportati, eliminati
  automaticamente secondo la configurazione applicativa.
- **Certificati:** `hypernode_security_shared_files` contiene i certificati SSL
  condivisi tra gli applicativi.

volume dei certificati nel backup e provare almeno una volta il ripristino di
MongoDB, configurazione gateway e certificati in un ambiente controllato.

## Porte esposte sull'host

| Porta host | Porta container | Servizio | Protocollo | Funzione |
| --- | --- | --- | --- | --- |
| `27017` | `27017` | `database` | TCP | MongoDB |
| `5672` | `5672` | `messagebroker` | TCP | RabbitMQ (AMQP) |
| `5500` | `5500` | `export` | TCP | Export Service |
| `8181` | `80` | `webserver` | TCP | Web server HTTP |
| `443` | `443` | `portbroker` | TCP | HTTPS |

> **Esposizione esterna:** pubblicare solo la porta `443`, eventualmente
> mappandola su una diversa porta pubblica. Le altre porte sono destinate alla
> comunicazione interna fra i container e non richiedono un mapping pubblico.

Configurare `firewalld` affinché soltanto `443/tcp` sia raggiungibile dalle
reti client autorizzate. Le porte `27017`, `5672`, `5500` e `8181`, se mappate
per esigenze operative, devono essere limitate alla sola rete amministrativa o
alla macchina locale.

## Verifica finale

L'installazione può essere considerata operativa quando tutti i container sono
in stato `running`:

```bash
docker compose ps
```

Verificare inoltre, tramite l'hostname HTTPS definitivo:

- `https://<hostname>/health` restituisce `200`;
- `https://<hostname>/api/v2/capabilities` restituisce `200`;
- l'interfaccia principale non restituisce `502`;
- dopo un reboot, recording e snapshot usano i dischi dati previsti;
- il certificato TLS è valido e soltanto le porte approvate sono esposte.

Per il monitoring del cliente usare `/health` come probe frequente e le route
`/api/v2/capabilities`, `/api/v2/services-capabilities` e `/api/v2/mapping`
come controlli applicativi periodici.

Aprire quindi `https://<ip-server>:443` in un browser. Deve comparire la pagina
di login del Configurator. Provare ad accedere con le credenziali iniziali:

| Campo | Valore |
| --- | --- |
| Username | `admin` |
| Password | `admin` |

Come collaudo finale, riavviare la macchina oppure tutti i container e
verificare che il sistema riparta correttamente, rispettando i requisiti di
disponibilità dei dischi e della rete delle telecamere.


