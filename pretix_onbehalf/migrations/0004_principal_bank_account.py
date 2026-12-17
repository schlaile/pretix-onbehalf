from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('pretix_onbehalf', '0003_commission_percent_precision'),
    ]

    operations = [
        migrations.AddField(
            model_name='principal',
            name='bank_account_holder',
            field=models.CharField(blank=True, default='', max_length=255),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name='principal',
            name='bank_iban',
            field=models.CharField(blank=True, default='', max_length=64),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name='principal',
            name='bank_bic',
            field=models.CharField(blank=True, default='', max_length=11),
            preserve_default=False,
        ),
    ]
