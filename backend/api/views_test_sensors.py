"""Read-only chart data for the separate test sensor dataset."""

from math import ceil
from datetime import timedelta

from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from .models import SimulatedSensorReading


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def test_sensor_history(request):
    rows = list(SimulatedSensorReading.objects.order_by('timestamp').values(
        'timestamp', 'temperature', 'ph',
    ))
    if not rows:
        return Response({'count': 0, 'source': 'dataofsensor.xlsx (simulated test data)',
                         'results': [], 'latest_results': []})
    step = max(1, ceil(len(rows) / 800))
    selected = rows[::step]
    if selected[-1] is not rows[-1]:
        selected.append(rows[-1])
    points = []
    previous = None
    for row in selected:
        if previous and row['timestamp'] - previous['timestamp'] > timedelta(minutes=16 * step):
            points.append({'timestamp': (previous['timestamp'] + timedelta(minutes=8 * step)).isoformat(),
                           'temperature': None, 'ph': None})
        points.append({'timestamp': row['timestamp'].isoformat(),
                       'temperature': row['temperature'], 'ph': row['ph']})
        previous = row
    return Response({'count': len(rows), 'source': 'dataofsensor.xlsx (simulated test data)',
                     'first': rows[0]['timestamp'].isoformat(),
                     'last': rows[-1]['timestamp'].isoformat(), 'results': points,
                     'latest_results': [dict(timestamp=row['timestamp'].isoformat(),
                                             temperature=row['temperature'], ph=row['ph'])
                                        for row in reversed(rows[-20:])]})
