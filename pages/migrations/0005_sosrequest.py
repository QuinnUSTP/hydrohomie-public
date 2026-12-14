import django.db.models.deletion
import django.utils.timezone
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('pages', '0004_resident_residentsession'),
    ]

    operations = [
        migrations.CreateModel(
            name='SosRequest',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('kind', models.CharField(max_length=40)),
                ('note', models.CharField(blank=True, max_length=300)),
                ('latitude', models.FloatField()),
                ('longitude', models.FloatField()),
                ('accuracy', models.FloatField(blank=True, null=True)),
                ('location_source', models.CharField(blank=True, max_length=20)),
                ('status', models.CharField(choices=[('sent', 'Sent'), ('received', 'Received'), ('dispatched', 'Rescuers on the way'), ('arrived', 'Rescuers arrived'), ('resolved', 'Resolved'), ('cancelled', 'Cancelled')], db_index=True, default='sent', max_length=12)),
                ('created_at', models.DateTimeField(db_index=True, default=django.utils.timezone.now)),
                ('updated_at', models.DateTimeField(default=django.utils.timezone.now)),
                ('resident', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='sos_requests', to='pages.resident')),
            ],
            options={
                'ordering': ['-created_at'],
            },
        ),
        migrations.AddConstraint(
            model_name='sosrequest',
            constraint=models.UniqueConstraint(condition=models.Q(('status__in', ('sent', 'received', 'dispatched', 'arrived'))), fields=('resident',), name='one_active_sos_per_resident'),
        ),
    ]
