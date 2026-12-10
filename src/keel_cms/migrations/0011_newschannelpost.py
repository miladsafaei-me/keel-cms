"""The Telegram news channel's "already sent" mark. A new table only, safe for the old code still serving."""
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("keel_cms", "0010_contentplan_scope_axes"),
    ]

    operations = [
        migrations.CreateModel(
            name="NewsChannelPost",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("chat_id", models.CharField(max_length=64)),
                ("message_id", models.BigIntegerField(blank=True, null=True)),
                ("sent_at", models.DateTimeField(auto_now_add=True)),
                (
                    "news_post",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="channel_posts",
                        to="keel_cms.newspost",
                    ),
                ),
            ],
            options={"db_table": "news_channel_post"},
        ),
        migrations.AddConstraint(
            model_name="newschannelpost",
            constraint=models.UniqueConstraint(fields=("news_post", "chat_id"), name="news_channel_post_once"),
        ),
    ]
