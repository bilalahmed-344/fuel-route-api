from rest_framework import serializers


class RouteRequestSerializer(serializers.Serializer):
    start = serializers.CharField(max_length=200, help_text='Place name or "lat,lng", in the USA')
    finish = serializers.CharField(max_length=200, help_text='Place name or "lat,lng", in the USA')

    def validate(self, data):
        if data["start"].strip().lower() == data["finish"].strip().lower():
            raise serializers.ValidationError("Start and finish must be different.")
        return data
