"""Real local FFmpeg on synthetic color PNGs, NOT a recording of the Screph GUI."""
import shutil
import pytest
from application_test_lab.guided_tour.encode import encode
from application_test_lab.guided_tour.io_utils import rgba_png, write_json


@pytest.mark.skipif(not shutil.which('ffmpeg') or not shutil.which('ffprobe'), reason='Локальный FFmpeg отсутствует; не устанавливаем')
def test_real_h264_from_synthetic_png(tmp_path):
    frames=[]
    (tmp_path/'frames').mkdir()
    for i,rgb in enumerate(((32,80,120,255),(120,80,32,255),(70,120,70,255))):
        name=f'frames/{i:06}.png'
        (tmp_path/name).write_bytes(rgba_png(320,200,bytes(rgb)*320*200))
        frames.append({'file':name,'duration':0.5})
    write_json(tmp_path/'movie.json',{'format':'screph.tour-movie.v1','writer_status':'passed',
                                    'frames':frames,'viewport':[320,200]})
    write_json(tmp_path/'tour-report.json',{'status':'passed','scope':'unit-test','preset':'full'})
    report=encode(tmp_path)
    assert report['status']=='passed',report
    assert (tmp_path/'tour.mp4').is_file()
    assert report['ffprobe']['streams'][0]['codec_name']=='h264'


def test_encoding_rejects_incomplete_capture(tmp_path):
    write_json(tmp_path/'movie.json',{'format':'screph.tour-movie.v1','writer_status':'failed'})
    with pytest.raises(ValueError): encode(tmp_path)
