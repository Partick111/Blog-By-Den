"""加密存量 AIConfig.llm_api_key 明文（安全修复第 5 项）

- 依赖 AI_CONFIG_ENCRYPTION_KEY 已配置（生产启动校验必填；本地开发需手动补到 .env）；
- 幂等：已是 enc:v1: 密文的记录跳过，空值跳过；
- 迁移前请备份 ai_config 表；密文强依赖当前密钥，更换密钥后用户需重新保存 Key。
"""

from django.db import migrations

from blog.crypto import ENCRYPTED_PREFIX, decrypt_secret, encrypt_secret


def encrypt_existing_keys(apps, schema_editor):
    AIConfig = apps.get_model("blog", "AIConfig")
    rows = list(
        AIConfig.objects.exclude(llm_api_key="").exclude(
            llm_api_key__startswith=ENCRYPTED_PREFIX
        )
    )
    # 先在内存中完成全部加密：密钥未配置 / 格式非法时直接失败，不写入半迁移数据
    encrypted = [(row.pk, encrypt_secret(row.llm_api_key)) for row in rows]
    for pk, value in encrypted:
        AIConfig.objects.filter(pk=pk).update(llm_api_key=value)


def decrypt_existing_keys(apps, schema_editor):
    AIConfig = apps.get_model("blog", "AIConfig")
    rows = list(AIConfig.objects.filter(llm_api_key__startswith=ENCRYPTED_PREFIX))
    decrypted = [(row.pk, decrypt_secret(row.llm_api_key)) for row in rows]
    for pk, value in decrypted:
        AIConfig.objects.filter(pk=pk).update(llm_api_key=value)


class Migration(migrations.Migration):

    dependencies = [
        ("blog", "0011_aiconfig_encrypt_llm_api_key"),
    ]

    operations = [
        migrations.RunPython(encrypt_existing_keys, decrypt_existing_keys),
    ]
