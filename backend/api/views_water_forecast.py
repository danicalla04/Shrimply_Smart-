from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from .water_forecast import current_water_forecast


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def water_quality_forecast(request):
    return Response(current_water_forecast())
