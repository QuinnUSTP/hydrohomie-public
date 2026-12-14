from django.db import models
from django.db.models import Q
from django.utils import timezone


class SosRequest(models.Model):
    '''One call for help from the phone app. Saved before anything is relayed to the hub.'''

    ACTIVE = ('sent', 'received', 'dispatched', 'arrived')
    STATUSES = [('sent', 'Sent'), ('received', 'Received'), ('dispatched', 'Rescuers on the way'),
                ('arrived', 'Rescuers arrived'), ('resolved', 'Resolved'), ('cancelled', 'Cancelled')]

    resident = models.ForeignKey('pages.Resident', on_delete=models.CASCADE, related_name='sos_requests')
    kind = models.CharField(max_length=40)
    note = models.CharField(max_length=300, blank=True)
    latitude = models.FloatField()
    longitude = models.FloatField()
    accuracy = models.FloatField(null=True, blank=True)
    location_source = models.CharField(max_length=20, blank=True)
    status = models.CharField(max_length=12, choices=STATUSES, default='sent', db_index=True)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        app_label = 'pages'
        ordering = ['-created_at']
        constraints = [models.UniqueConstraint(
            fields=['resident'], condition=Q(status__in=('sent', 'received', 'dispatched', 'arrived')),
            name='one_active_sos_per_resident')]

    def __str__(self):
        return '%s from %s (%s)' % (self.kind, self.resident.username, self.status)
