from django import forms

from .models import Movie
from .utils import extract_youtube_id


class MovieAdminForm(forms.ModelForm):
    class Meta:
        model = Movie
        fields = '__all__'

    def clean_trailer_url(self):
        url = self.cleaned_data.get('trailer_url')
        if url and not extract_youtube_id(url):
            raise forms.ValidationError(
                "Please provide a valid YouTube URL (youtube.com/watch?v=..., youtu.be/..., or /shorts/...)."
            )
        return url
