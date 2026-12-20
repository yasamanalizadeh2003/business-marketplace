from django.db import migrations


def fix_audience(apps, schema_editor):
    """اعلان‌های تغییر وضعیت سفارش با مخاطب حروف کوچک ذخیره شده بودند."""

    Notification = apps.get_model('core', 'Notification')
    Notification.objects.filter(audience='buyer').update(audience='BUYER')
    Notification.objects.filter(audience='seller').update(audience='SELLER')


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0003_notification'),
    ]

    operations = [
        migrations.RunPython(fix_audience, migrations.RunPython.noop),
    ]
