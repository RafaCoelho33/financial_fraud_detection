import sys
import psycopg2
import paramiko

# Garante suporte a caracteres UTF-8 no terminal Windows
if sys.platform == "win32" and hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

# Compatibilidade para versões recentes do paramiko com sshtunnel
if not hasattr(paramiko, "DSSKey"):
    paramiko.DSSKey = paramiko.RSAKey

from sshtunnel import SSHTunnelForwarder
# ==========================================
# 1. Configurações de Acesso SSH (Bastion / EC2)
# ==========================================
SSH_HOST = "184.73.17.158"              # IP público ou DNS da instância EC2 (Bastion)
SSH_PORT = 22
SSH_USER = "ec2-user"                      # ou 'ubuntu' conforme a AMI
SSH_PKEY = r"C:\Users\rafae\Downloads\ffd-key.pem" # Caminho para sua chave privada (.pem)
# SSH_PASSWORD = "..."                     # Use se a autenticação for por senha
# ==========================================
# 2. Configurações do Banco de Dados (AWS RDS)
# ==========================================
RDS_HOST = "financial-fraud-detection.cit8u8suo4an.us-east-1.rds.amazonaws.com"
RDS_PORT = 5432
DB_NAME = "postgres"
DB_USER = "financialfraud"
DB_PASSWORD = "yAdMAKtlMf9oUPXhvnvL"
def test_db_connection_via_ssh():
    conn = None
    try:
        print("🔌 Estabelecendo túnel SSH com o Bastion host...")
        with SSHTunnelForwarder(
            (SSH_HOST, SSH_PORT),
            ssh_username=SSH_USER,
            ssh_pkey=SSH_PKEY,
            # ssh_password=SSH_PASSWORD,
            remote_bind_address=(RDS_HOST, RDS_PORT)
        ) as tunnel:
            print(f"✅ Túnel SSH ativo na porta local: {tunnel.local_bind_port}")
            
            print("📦 Conectando ao PostgreSQL via túnel...")
            conn = psycopg2.connect(
                host="127.0.0.1",
                port=tunnel.local_bind_port,
                database=DB_NAME,
                user=DB_USER,
                password=DB_PASSWORD,
                sslmode="prefer"
            )
            
            cur = conn.cursor()
            cur.execute("SELECT version();")
            db_version = cur.fetchone()[0]
            print(f"🚀 Conexão ao RDS efetuada com sucesso!\nVersão do PostgreSQL: {db_version}")
            cur.close()
    except Exception as e:
        print(f"❌ Erro durante o teste de conexão via túnel SSH: {e}")
        raise
    finally:
        if conn and not conn.closed:
            conn.close()
            print("🔒 Conexão com o banco finalizada.")
if __name__ == "__main__":
    test_db_connection_via_ssh()