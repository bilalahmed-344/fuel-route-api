from urllib.parse import urlencode

from django.shortcuts import render
from django.urls import reverse
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from .serializers import RouteRequestSerializer
from .services.fuel import NoFeasiblePlan
from .services.ors import RoutingError
from .services.planner import build_plan


def _plan_or_error(data):
    """Return (plan, None) or (None, (message, http_status))."""
    try:
        return build_plan(data["start"], data["finish"]), None
    except NoFeasiblePlan as exc:
        return None, (str(exc), status.HTTP_422_UNPROCESSABLE_ENTITY)
    except RoutingError as exc:
        return None, (str(exc), status.HTTP_400_BAD_REQUEST)


class RoutePlanView(APIView):
    """POST {"start": "...", "finish": "..."} (GET with query params also works)."""

    def post(self, request):
        return self._handle(request, request.data)

    def get(self, request):
        return self._handle(request, request.query_params)

    def _handle(self, request, payload):
        serializer = RouteRequestSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        plan, error = _plan_or_error(serializer.validated_data)
        if error:
            return Response({"error": error[0]}, status=error[1])
        query = urlencode(serializer.validated_data)
        plan["map_url"] = request.build_absolute_uri(f"{reverse('route-map')}?{query}")
        return Response(plan)


def route_map(request):
    """HTML map of the route and fuel stops (Leaflet + OpenStreetMap, no key needed)."""
    serializer = RouteRequestSerializer(data=request.GET)
    if not serializer.is_valid():
        return render(request, "routing/map.html", {"error": serializer.errors}, status=400)
    plan, error = _plan_or_error(serializer.validated_data)
    if error:
        return render(request, "routing/map.html", {"error": error[0]}, status=error[1])
    return render(request, "routing/map.html", {"plan": plan})
