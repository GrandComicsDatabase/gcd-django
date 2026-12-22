import io
import os

import numpy as np
import pytest
from PIL import Image as pyImage
from PIL import ImageCms, ImageDraw

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse

from apps.gcd.models import Cover, VCS_Codes
from apps.oi import states
from apps.oi.models import Changeset, CoverRevision, CTYPES, IssueRevision


@pytest.fixture
def media_root(tmp_path):
    os.makedirs(tmp_path / 'img' / 'gcd' / 'new_covers' / 'tmp')
    with override_settings(MEDIA_ROOT=f'{tmp_path}/'):
        yield tmp_path


@pytest.fixture
def tmp_dir(media_root):
    return media_root / 'img' / 'gcd' / 'new_covers' / 'tmp'


@pytest.fixture
def outside_file(media_root):
    outside = media_root / 'outside.jpg'
    outside.write_bytes(b'not to be touched')
    return outside


def _gatefold_data(issue, scan_name, **kwargs):
    data = {'left': 0, 'width': 500, 'real_width': 1000, 'top': 0,
            'height': 600, 'issue_id': issue.id, 'scan_name': scan_name,
            'source': 'scanned myself', 'comments': ''}
    data.update(kwargs)
    return data


@pytest.mark.django_db
def test_gatefold_requires_login(client, any_added_issue, outside_file):
    response = client.post(
      reverse('gatefold_cover'),
      _gatefold_data(any_added_issue, '../../../../outside.jpg',
                     discard='Discard'))

    assert response.status_code == 302
    assert reverse('login') in response['Location']
    assert outside_file.exists()


@pytest.mark.django_db
@pytest.mark.parametrize('scan_name', [
  '../../../../outside.jpg',
  '{media_root}/outside.jpg',
])
def test_gatefold_rejects_path_outside_tmp_dir(
  client, any_indexer, any_added_issue, media_root, outside_file, scan_name):
    client.force_login(any_indexer)

    response = client.post(
      reverse('gatefold_cover'),
      _gatefold_data(any_added_issue,
                     scan_name.format(media_root=media_root),
                     discard='Discard'))

    assert response.status_code == 200
    assert outside_file.exists()


@pytest.mark.django_db
def test_gatefold_rejects_scan_of_other_user(
  client, any_indexer, any_added_issue, tmp_dir):
    other_scan = tmp_dir / ('%d_%d.jpg' % (any_indexer.id + 1,
                                           any_added_issue.id))
    other_scan.write_bytes(b'upload of another user')
    client.force_login(any_indexer)

    response = client.post(
      reverse('gatefold_cover'),
      _gatefold_data(any_added_issue, other_scan.name, discard='Discard'))

    assert response.status_code == 200
    assert other_scan.exists()


@pytest.mark.django_db
def test_gatefold_discard_removes_own_scan(
  client, any_indexer, any_added_issue, tmp_dir):
    own_scan = tmp_dir / ('%d_%d.jpg' % (any_indexer.id, any_added_issue.id))
    own_scan.write_bytes(b'own upload')
    client.force_login(any_indexer)

    response = client.post(
      reverse('gatefold_cover'),
      _gatefold_data(any_added_issue, own_scan.name, discard='Discard'))

    assert response.status_code == 302
    assert not own_scan.exists()


def _write_scan(tmp_dir, user, issue):
    scan = tmp_dir / ('%d_%d.jpg' % (user.id, issue.id))
    pyImage.new('RGB', (1000, 600), 'white').save(scan)
    return scan


@pytest.mark.django_db
def test_gatefold_keeps_selection_inside_scan(
  client, any_indexer, any_added_issue, tmp_dir):
    scan = _write_scan(tmp_dir, any_indexer, any_added_issue)
    client.force_login(any_indexer)

    response = client.post(
      reverse('gatefold_cover'),
      _gatefold_data(any_added_issue, scan.name, left=501, width=500,
                     top=-1, height=602))

    assert response.status_code == 302
    revision = CoverRevision.objects.get(issue=any_added_issue)
    assert (revision.front_left, revision.front_right,
            revision.front_top, revision.front_bottom) == (501, 1000, 0, 600)
    assert not scan.exists()


@pytest.mark.django_db
def test_gatefold_upload_and_selection(client, any_indexer, any_added_issue,
                                       media_root):
    scan = io.BytesIO()
    pyImage.new('RGB', (1000, 600), 'white').save(scan, 'JPEG')
    client.force_login(any_indexer)

    response = client.post(
      reverse('upload_cover', kwargs={'issue_id': any_added_issue.id}),
      {'scan': SimpleUploadedFile('gatefold.jpg', scan.getvalue()),
       'source': 'scanned myself', 'is_gatefold': 'on', 'comments': ''})

    assert response.status_code == 200
    scan_name = response.context['form'].initial['scan_name']
    assert scan_name == '%d_%d.jpg' % (any_indexer.id, any_added_issue.id)

    response = client.post(
      reverse('gatefold_cover'),
      _gatefold_data(any_added_issue, scan_name, left=500))

    assert response.status_code == 302
    revision = CoverRevision.objects.get(issue=any_added_issue)
    assert (revision.front_left, revision.front_right) == (500, 1000)


@pytest.mark.django_db
@pytest.mark.parametrize('selection', [
  {'left': 0, 'width': 1},
  {'left': 0, 'width': 0},
  {'left': 990, 'width': 500},
  {'top': 0, 'height': 1},
])
def test_gatefold_rejects_too_small_front_part(
  client, any_indexer, any_added_issue, tmp_dir, selection):
    scan = _write_scan(tmp_dir, any_indexer, any_added_issue)
    client.force_login(any_indexer)
    changesets = Changeset.objects.count()

    response = client.post(
      reverse('gatefold_cover'),
      _gatefold_data(any_added_issue, scan.name, **selection))

    assert response.status_code == 200
    assert Changeset.objects.count() == changesets
    assert scan.exists()


@pytest.mark.django_db
def test_move_cover_refuses_no_difference_variant(
        client, any_indexer, any_added_issue, any_added_variant):
    variant = any_added_variant
    variant.variant_cover_status = VCS_Codes.NO_DIFFERENCE
    variant.save()
    cover = Cover.objects.create(issue=any_added_issue)
    # The move clones the approved upload revision of the cover.
    upload = Changeset.objects.create(
      indexer=any_indexer, state=states.APPROVED,
      change_type=CTYPES['cover'])
    CoverRevision.objects.create(changeset=upload, cover=cover,
                                 issue=any_added_issue, committed=True)
    changeset = Changeset.objects.create(
      indexer=any_indexer, state=states.OPEN,
      change_type=CTYPES['two_issues'])
    IssueRevision.clone(data_object=variant, changeset=changeset)
    IssueRevision.clone(data_object=any_added_issue, changeset=changeset)
    any_indexer.is_superuser = True
    any_indexer.save()
    client.force_login(any_indexer)

    response = client.post(reverse('move_cover',
                                   kwargs={'id': changeset.id,
                                           'cover_id': cover.id}),
                           follow=True)

    assert not CoverRevision.objects.filter(changeset=changeset).exists()
    assert 'cover status &quot;No Difference&quot;' in (
      response.content.decode())


# The tests below draw a scan: a white page with a cover on it, whose four
# quarters have one color each. The corners are the ones a user sets.
COLORS = [(200, 30, 40), (30, 160, 60), (30, 60, 200), (230, 200, 40)]
SCAN_SIZE = (1200, 1500)
# A cover of 800 x 1100 pixels, tilted by about 5 degrees.
TILTED = [(196, 150), (993, 220), (897, 1316), (100, 1246)]
REFUSED = 'The corners do not fit the scan. Please choose the scan again ' \
          'and set its corners.'


def _corners(points):
    """Returns the points as the page sends them in the field corners."""
    return ' '.join('%s,%s' % tuple(point) for point in points)


def _draw_scan(points=TILTED, size=SCAN_SIZE):
    """Returns the picture of a scan with a cover at the four points."""
    scan = pyImage.new('RGB', size, 'white')
    points = np.array(points, dtype=float)
    middle = points.mean(axis=0)
    for k, color in enumerate(COLORS):
        quarter = [points[k], (points[k] + points[(k + 1) % 4]) / 2, middle,
                   (points[k] + points[k - 1]) / 2]
        ImageDraw.Draw(scan).polygon([tuple(p) for p in quarter], fill=color)
    return scan


def _file(picture, name='scan.jpg', **kwargs):
    """Returns the picture as the file of an upload."""
    content = io.BytesIO()
    if name.endswith('.jpg'):
        kwargs = {'quality': 95, **kwargs}
    picture.save(content, 'JPEG' if name.endswith('.jpg') else 'PNG',
                 **kwargs)
    return SimpleUploadedFile(name, content.getvalue())


def _upload(client, url, scan, corners=None, **kwargs):
    """Sends the upload form of the page at url."""
    data = {'scan': scan, 'source': 'scanned myself', 'comments': ''}
    if corners is not None:
        data['corners'] = corners
    return client.post(url, {**data, **kwargs})


def _new_cover_url(issue):
    """Returns the URL of the page that uploads a cover to the issue."""
    return reverse('upload_cover', kwargs={'issue_id': issue.id})


def _cover_url(route, issue, indexer):
    """Returns the URL of an upload page: new, replacement or variant."""
    if route == 'variant':
        return reverse('upload_variant', kwargs={'issue_id': issue.id})
    if route == 'new':
        return _new_cover_url(issue)
    cover = Cover.objects.create(issue=issue)
    # A replacement follows the approved upload of the cover.
    upload = Changeset.objects.create(
      indexer=indexer, state=states.APPROVED, change_type=CTYPES['cover'])
    CoverRevision.objects.create(changeset=upload, cover=cover, issue=issue,
                                 committed=True)
    return reverse('replace_cover', kwargs={'cover_id': cover.id})


def _stored(response):
    """Returns the path of the scan stored by a successful upload."""
    assert response.status_code == 302
    revision = CoverRevision.objects.latest('id')
    assert response['Location'] == reverse(
      'upload_cover_complete', kwargs={'revision_id': revision.id})
    folder = revision.base_dir()
    names = [name for name in os.listdir(folder)
             if os.path.splitext(name)[0] == str(revision.id)]
    assert len(names) == 1
    return os.path.join(folder, names[0])


def _corner_colors(picture):
    """Returns the color near each corner, clockwise from the top left."""
    width, height = picture.size
    picture = picture.convert('RGB')
    return [picture.getpixel((int(width * x), int(height * y)))
            for x, y in [(.1, .1), (.9, .1), (.9, .9), (.1, .9)]]


def _assert_colors(found, expected):
    """Asserts equal colors, but for what JPEG changes."""
    assert np.abs(np.array(found) - np.array(expected)).max() < 12, found


def _files(folder):
    """Returns every file under the folder."""
    return [path for path in folder.rglob('*') if path.is_file()]


@pytest.mark.django_db
@pytest.mark.parametrize('corners', [None, ''])
@pytest.mark.parametrize('route', ['new', 'replacement', 'variant'])
def test_upload_without_corners_stores_file_as_sent(
        client, any_indexer, any_added_issue, media_root, route, corners):
    """A scan without corners is stored byte for byte as it was sent."""
    scan = _file(_draw_scan())
    client.force_login(any_indexer)

    response = _upload(client,
                       _cover_url(route, any_added_issue, any_indexer),
                       scan, corners)

    scan.seek(0)
    with open(_stored(response), 'rb') as stored:
        assert stored.read() == scan.read()


@pytest.mark.django_db
@pytest.mark.parametrize('turns', [0, 1, 2, 3])
@pytest.mark.parametrize('route', ['new', 'replacement', 'variant'])
def test_upload_trims_straightens_and_turns(
        client, any_indexer, any_added_issue, media_root, route, turns):
    """The stored cover is the tilted one of the scan, cut at its corners;
    the first of the corners is its top left one, so each quarter turn
    starts one corner earlier. The thumbnails show the same."""
    client.force_login(any_indexer)
    points = TILTED[4 - turns:] + TILTED[:4 - turns]

    response = _upload(client,
                       _cover_url(route, any_added_issue, any_indexer),
                       _file(_draw_scan(), 'scan.png'), _corners(points))

    path = _stored(response)
    colors = COLORS[4 - turns:] + COLORS[:4 - turns]
    assert path.endswith('.jpg')
    with pyImage.open(path) as cover:
        assert cover.format == 'JPEG'
        size = cover.size if turns % 2 == 0 else cover.size[::-1]
        assert abs(size[0] - 800) <= 1 and abs(size[1] - 1100) <= 1
        _assert_colors(_corner_colors(cover), colors)
        # No white of the page is left along the edges.
        edge = cover.crop((3, 3, cover.width - 3, cover.height - 3))
        assert edge.getchannel('B').getextrema()[1] < 245
    folder, name = os.path.split(path)
    with pyImage.open(os.path.join(folder, 'w200', name)) as thumbnail:
        _assert_colors(_corner_colors(thumbnail), colors)


# A phone camera: 26 mm on a 35 mm film, of diagonal 43.27 mm.
PHONE = 26 / 43.27 * np.hypot(1200, 1500)


@pytest.mark.django_db
@pytest.mark.parametrize('angles, focal', [
  ((20, -15), 2000), ((25, 10), 2000), ((10, 25), 2000),
  ((25, 0), PHONE), ((0, 25), PHONE)])
def test_upload_slanted_photo_gets_proportion_of_cover(
        client, any_indexer, any_added_issue, media_root, angles, focal):
    """A photo taken at a slant of a cover of 2 to 3 becomes 2 to 3.
    Turned about one axis only, the cover keeps two sides parallel and its
    four corners tell no focal length: there the camera is a phone."""
    down, across = np.radians(angles)
    turn = np.array([[np.cos(across), 0, np.sin(across)],
                     [0, 1, 0],
                     [-np.sin(across), 0, np.cos(across)]]) @ np.array(
                    [[1, 0, 0],
                     [0, np.cos(down), -np.sin(down)],
                     [0, np.sin(down), np.cos(down)]])
    cover = np.array([(-1, -1.5, 0), (1, -1.5, 0), (1, 1.5, 0),
                      (-1, 1.5, 0)]) @ turn.T + (0, 0, 6)
    # The camera looks at the middle of the photo.
    points = (focal * cover[:, :2] / cover[:, 2:] + (600, 750)).round()
    client.force_login(any_indexer)

    response = _upload(client, _new_cover_url(any_added_issue),
                       _file(_draw_scan(points)),
                       _corners(points.astype(int)))

    with pyImage.open(_stored(response)) as cover:
        assert cover.width / cover.height == pytest.approx(2 / 3, rel=.01)
        _assert_colors(_corner_colors(cover), COLORS)


@pytest.mark.django_db
@pytest.mark.parametrize('orientation, saved', [
  (2, pyImage.Transpose.FLIP_LEFT_RIGHT),
  (3, pyImage.Transpose.ROTATE_180),
  (4, pyImage.Transpose.FLIP_TOP_BOTTOM),
  (5, pyImage.Transpose.TRANSPOSE),
  (6, pyImage.Transpose.ROTATE_90),
  (7, pyImage.Transpose.TRANSVERSE),
  (8, pyImage.Transpose.ROTATE_270)])
def test_upload_corners_are_those_of_upright_photo(
        client, any_indexer, any_added_issue, media_root, orientation,
        saved):
    """A camera saves the photo turned and notes it (EXIF orientation);
    the browser shows it upright, and so are the corners it sends."""
    exif = pyImage.Exif()
    exif[0x0112] = orientation
    client.force_login(any_indexer)

    response = _upload(client, _new_cover_url(any_added_issue),
                       _file(_draw_scan().transpose(saved), exif=exif),
                       _corners(TILTED))

    with pyImage.open(_stored(response)) as cover:
        assert abs(cover.width - 800) <= 1 and abs(cover.height - 1100) <= 1
        _assert_colors(_corner_colors(cover), COLORS)
        # Nothing asks to turn the stored cover once more.
        assert cover.getexif().get(0x0112, 1) == 1


@pytest.mark.django_db
@pytest.mark.parametrize('mode, name', [
  ('RGBA', 'scan.png'), ('P', 'scan.png'), ('L', 'scan.png'),
  ('I;16', 'scan.png'), ('CMYK', 'scan.jpg'), ('L', 'scan.jpg')])
def test_upload_trims_every_kind_of_picture(
        client, any_indexer, any_added_issue, media_root, mode, name):
    """Pictures with transparency, a palette, four inks or grey only come
    out as a JPEG with the colors of the picture."""
    scan = _draw_scan()
    # A palette of the colors of the scan, not the web one in dots.
    scan = scan.convert('L').convert(mode) if mode == 'I;16' else (
      scan.convert(mode, palette=pyImage.Palette.ADAPTIVE))
    client.force_login(any_indexer)

    response = _upload(client, _new_cover_url(any_added_issue),
                       _file(scan, name), _corners(TILTED))

    expected = [scan.convert('RGB').getpixel(point) for point in
                [(270, 260), (900, 320), (820, 1210), (190, 1140)]]
    with pyImage.open(_stored(response)) as cover:
        assert (cover.format, cover.mode) == ('JPEG', 'RGB')
        _assert_colors(_corner_colors(cover), expected)


@pytest.mark.django_db
def test_upload_keeps_color_profile(client, any_indexer, any_added_issue,
                                    media_root):
    """The trimmed cover keeps the color profile of the scan."""
    profile = ImageCms.ImageCmsProfile(
      ImageCms.createProfile('sRGB')).tobytes()
    client.force_login(any_indexer)

    response = _upload(client, _new_cover_url(any_added_issue),
                       _file(_draw_scan(), icc_profile=profile),
                       _corners(TILTED))

    with pyImage.open(_stored(response)) as cover:
        assert cover.info.get('icc_profile') == profile


@pytest.mark.django_db
def test_upload_drops_profile_of_four_inks(client, any_indexer,
                                           any_added_issue, media_root):
    """The profile of a scan in four inks describes inks, not the RGB
    colors of the trimmed cover: the cover has no profile."""
    profile = ImageCms.ImageCmsProfile(
      ImageCms.createProfile('sRGB')).tobytes()
    scan = _draw_scan().convert('CMYK')
    client.force_login(any_indexer)

    response = _upload(client, _new_cover_url(any_added_issue),
                       _file(scan, icc_profile=profile), _corners(TILTED))

    with pyImage.open(_stored(response)) as cover:
        assert cover.mode == 'RGB'
        assert 'icc_profile' not in cover.info


@pytest.mark.django_db
@pytest.mark.parametrize('mode', ['RGBA', 'P'])
def test_upload_keeps_color_profile_of_png(client, any_indexer,
                                           any_added_issue, media_root,
                                           mode):
    """The profile of a PNG with transparency or a palette describes its
    RGB colors: the trimmed cover keeps it."""
    profile = ImageCms.ImageCmsProfile(
      ImageCms.createProfile('sRGB')).tobytes()
    scan = _draw_scan().convert(mode)
    client.force_login(any_indexer)

    response = _upload(client, _new_cover_url(any_added_issue),
                       _file(scan, 'scan.png', icc_profile=profile),
                       _corners(TILTED))

    with pyImage.open(_stored(response)) as cover:
        assert cover.info.get('icc_profile') == profile


def _bands(size, width=3):
    """Returns a picture of black and white squares of the width."""
    down, across = np.mgrid[:size[1], :size[0]]
    squares = (across // width + down // width) % 2
    return pyImage.fromarray((squares * 255).astype(np.uint8)).convert('RGB')


@pytest.mark.django_db
def test_upload_with_corners_on_the_edges_keeps_the_scan(
        client, any_indexer, any_added_issue, media_root):
    """Trim without moving a corner sends the four corners of the image,
    two of them on its right and bottom edges: the stored cover is the
    scan, pixel by pixel but for what JPEG changes at the quality of the
    other trimmed covers."""
    scan = _bands(SCAN_SIZE)
    client.force_login(any_indexer)

    response = _upload(client, _new_cover_url(any_added_issue),
                       _file(scan, 'scan.png'),
                       '0,0 1200,0 1200,1500 0,1500')

    with pyImage.open(_stored(response)) as cover:
        assert cover.size == SCAN_SIZE
        found = np.asarray(cover.convert('RGB'), dtype=int)
    difference = np.abs(found - np.asarray(scan, dtype=int))
    assert difference.mean() < 2
    assert difference[-200:, :200].mean() < 2


@pytest.mark.django_db
def test_upload_cover_up_to_the_edges_has_no_dark_border(
        client, any_indexer, any_added_issue, media_root):
    """A photo whose cover fills it up to its edges keeps the color of
    the cover in the last rows and columns of the trimmed cover."""
    color = COLORS[3]
    client.force_login(any_indexer)

    response = _upload(client, _new_cover_url(any_added_issue),
                       _file(pyImage.new('RGB', SCAN_SIZE, color),
                             'scan.png'),
                       '0,0 1200,0 1150,1500 50,1500')

    with pyImage.open(_stored(response)) as cover:
        found = np.asarray(cover.convert('RGB'), dtype=int)
    assert np.abs(found - np.array(color)).max() < 12


@pytest.mark.django_db
def test_upload_straightens_lines_without_steps(
        client, any_indexer, any_added_issue, media_root):
    """The edge of a cover drawn half black and half white, photographed
    turned by 7 degrees, comes out straight: in each row of the trimmed
    cover it is where the rows around it place it, not a pixel off."""
    upright = pyImage.new('RGB', (2400, 3000), 'white')
    ImageDraw.Draw(upright).rectangle((0, 0, 1199, 2999), fill='black')
    # Turned and halved, so the edge is smooth as in a real photo.
    photo = upright.rotate(7, resample=pyImage.Resampling.BICUBIC,
                           expand=True, fillcolor='white')
    width, height = photo.size
    photo = photo.resize((width // 2, height // 2),
                         pyImage.Resampling.LANCZOS)
    turn = np.radians(7)
    corners = [((np.cos(turn) * x + np.sin(turn) * y + width / 2) / 2,
                (-np.sin(turn) * x + np.cos(turn) * y + height / 2) / 2)
               for x, y in [(-1200, -1500), (1200, -1500), (1200, 1500),
                            (-1200, 1500)]]
    client.force_login(any_indexer)

    response = _upload(client, _new_cover_url(any_added_issue),
                       _file(photo, 'scan.png'),
                       _corners(np.round(corners).astype(int)))

    with pyImage.open(_stored(response)) as cover:
        grey = np.asarray(cover.convert('L'), dtype=float)
    # The share of black in 80 pixels around the edge places it in a row.
    edge = (1 - grey[100:-100, 560:640] / 255).sum(axis=1)
    rows = np.arange(len(edge))
    line = np.polyval(np.polyfit(rows, edge, 1), rows)
    assert abs(edge.mean() - 40) < 1
    assert np.abs(edge - line).max() < .2


@pytest.mark.django_db
def test_upload_size_is_nearest_whole_pixel(
        client, any_indexer, any_added_issue, media_root):
    """A square cover with sides of 800.56 pixels in the scan becomes a
    cover of 801 x 801 pixels."""
    points = [(100, 100), (899, 150), (849, 949), (50, 899)]
    client.force_login(any_indexer)

    response = _upload(client, _new_cover_url(any_added_issue),
                       _file(_draw_scan(points)), _corners(points))

    side = round(np.hypot(799, 50))
    with pyImage.open(_stored(response)) as cover:
        assert cover.size == (side, side) == (801, 801)


@pytest.mark.django_db
def test_upload_photo_filled_by_slanted_cover(
        client, any_indexer, any_added_issue, media_root):
    """A phone photo of a cover of 2 to 3 lying on a table, taken at 35
    degrees and filled by it, makes a cover larger than the photo
    (1190 x 1771 pixels): it is not refused."""
    points = [(5, 19), (1195, 19), (915, 1137), (285, 1137)]
    client.force_login(any_indexer)

    response = _upload(client, _new_cover_url(any_added_issue),
                       _file(_draw_scan(points)), _corners(points))

    with pyImage.open(_stored(response)) as cover:
        assert cover.width * cover.height > SCAN_SIZE[0] * SCAN_SIZE[1]
        assert cover.width / cover.height == pytest.approx(2 / 3, rel=.01)
        _assert_colors(_corner_colors(cover), COLORS)


@pytest.mark.django_db
def test_upload_refuses_cover_more_than_twice_the_scan(
        client, any_indexer, any_added_issue, media_root):
    """Corners whose cover would be 1200 x 3802 pixels, two and a half
    times the scan, are refused."""
    client.force_login(any_indexer)

    response = _upload(client, _new_cover_url(any_added_issue),
                       _file(_draw_scan()),
                       '420,150 780,150 1200,1500 0,1500')

    assert response.status_code == 200
    assert REFUSED in response.content.decode()
    assert _files(media_root) == []


@pytest.mark.django_db
def test_upload_refuses_corners_in_scan_one_pixel_too_long(
        client, any_indexer, any_added_issue, media_root):
    """A picture of 32767 pixels, the first length the cut cannot take,
    gets the message of the corners, not an error of the site."""
    client.force_login(any_indexer)

    response = _upload(client, _new_cover_url(any_added_issue),
                       _file(pyImage.new('L', (32767, 500)), 'scan.png'),
                       '0,0 32767,0 32767,500 0,500')

    assert response.status_code == 200
    assert REFUSED in response.content.decode()
    assert _files(media_root) == []


@pytest.mark.django_db
def test_upload_refuses_slant_larger_than_scan(
        client, any_indexer, any_added_issue, media_root):
    """Corners of a slant no cover can have, which would make a cover of
    1167 x 5641 pixels, more than three times the scan, are refused."""
    client.force_login(any_indexer)

    response = _upload(client, _new_cover_url(any_added_issue),
                       _file(_draw_scan()),
                       '188,315 195,93 1109,336 391,1256')

    assert response.status_code == 200
    assert REFUSED in response.content.decode()
    assert _files(media_root) == []


@pytest.mark.django_db
@pytest.mark.parametrize('corners', [
  'corners', '1,2', '0,0 900,0 900,900', '0,0 9,0 9,9 0,9 0,5',
  '0,0 900 900,900 0,900', '0,0,0 900,0,0 900,900,0 0,900,0',
  'nan,0 900,0 900,900 0,900', '0,0 inf,0 inf,900 0,900',
  _corners([TILTED[0], TILTED[2], TILTED[1], TILTED[3]]),
  _corners(TILTED[::-1]),
  '-1,0 900,0 900,900 0,900', '0,0 1201,0 1201,900 0,900',
  '0,0 900,0 900,1501 0,1501',
  # on a line; a corner pushed in; smaller than a pixel
  '0,0 400,0 800,0 1200,0', '0,0 900,0 100,100 0,900',
  '0,0 .3,0 .3,.3 0,.3',
  # a slant no cover can have: 1101 x 70897 pixels
  '50,350 50,300 1200,150 1150,1250',
])
def test_upload_refuses_corners_of_no_cover(
        client, any_indexer, any_added_issue, media_root, corners):
    """Corners that are not those of a cover in the scan are refused with
    a message; no change and no file is left."""
    client.force_login(any_indexer)
    changesets = Changeset.objects.count()

    response = _upload(client, _new_cover_url(any_added_issue),
                       _file(_draw_scan()), corners)

    assert response.status_code == 200
    assert response.context['info'] == REFUSED
    assert REFUSED in response.content.decode()
    assert Changeset.objects.count() == changesets
    assert _files(media_root) == []


@pytest.mark.django_db
def test_upload_refuses_corners_in_scan_too_long_to_cut(
        client, any_indexer, any_added_issue, media_root):
    """A picture longer than the cut can take gets the same message."""
    client.force_login(any_indexer)

    response = _upload(client, _new_cover_url(any_added_issue),
                       _file(pyImage.new('L', (33000, 500))),
                       '0,0 33000,0 33000,500 0,500')

    assert response.status_code == 200
    assert REFUSED in response.content.decode()
    assert _files(media_root) == []


@pytest.mark.django_db
def test_upload_shows_error_of_hidden_corners_field(
        client, any_indexer, any_added_issue, media_root):
    """What the form itself refuses in the hidden field is on the page."""
    client.force_login(any_indexer)

    response = _upload(client, _new_cover_url(any_added_issue),
                       _file(_draw_scan()), '0,0\x00')

    assert response.status_code == 200
    errors = response.context['form'].errors['corners']
    assert errors and str(errors) in response.content.decode()


@pytest.mark.django_db
def test_upload_with_corners_refuses_broken_picture(
        client, any_indexer, any_added_issue, media_root):
    """A file that ends halfway gives the same message as without
    corners."""
    whole = _file(_draw_scan()).read()
    client.force_login(any_indexer)
    changesets = Changeset.objects.count()

    pages = [_upload(client, _new_cover_url(any_added_issue),
                     SimpleUploadedFile('scan.jpg', whole[:len(whole) // 2]),
                     corners)
             for corners in ('', _corners(TILTED))]

    for response in pages:
        assert response.status_code == 200
        assert response.context['info'] == (
          'Error: File "scan.jpg" is not a valid picture.')
    assert Changeset.objects.count() == changesets
    assert _files(media_root) == []


@pytest.mark.django_db
def test_upload_refuses_cover_too_small_once_trimmed(
        client, any_indexer, any_added_issue, media_root):
    """The least size holds for the trimmed cover, not for the scan."""
    client.force_login(any_indexer)
    changesets = Changeset.objects.count()

    response = _upload(client, _new_cover_url(any_added_issue),
                       _file(_draw_scan()),
                       '100,100 499,100 499,800 100,800')

    assert response.status_code == 200
    assert response.context['info'] == (
      'Image is too small, only (399, 700) in size.')
    assert Changeset.objects.count() == changesets
    assert _files(media_root) == []


@pytest.mark.django_db
def test_wraparound_is_halved_after_the_trim(
        client, any_indexer, any_added_issue, media_root):
    """The front of a wraparound is the right half of the trimmed scan."""
    client.force_login(any_indexer)

    response = _upload(client, _new_cover_url(any_added_issue),
                       _file(_draw_scan()),
                       '100,100 1100,100 1100,800 100,800',
                       is_wraparound='on')

    _stored(response)
    revision = CoverRevision.objects.latest('id')
    assert (revision.front_left, revision.front_right, revision.front_top,
            revision.front_bottom) == (500, 1000, 0, 700)


@pytest.mark.django_db
def test_gatefold_selection_is_made_on_trimmed_scan(
        client, any_indexer, any_added_issue, tmp_dir):
    """The page that selects the front of a gatefold gets the trimmed
    scan."""
    client.force_login(any_indexer)

    response = _upload(client, _new_cover_url(any_added_issue),
                       _file(_draw_scan(), 'scan.png'), _corners(TILTED),
                       is_gatefold='on')

    assert response.status_code == 200
    initial = response.context['form'].initial
    assert abs(initial['real_width'] - 800) <= 1
    with pyImage.open(tmp_dir / initial['scan_name']) as cover:
        assert cover.size[0] == initial['real_width']
        _assert_colors(_corner_colors(cover), COLORS)


@pytest.mark.django_db
@pytest.mark.parametrize('mistake', [
  {'source': ''},
  {'scan': ''},
  {'corners': 'corners'},
  {'corners': '100,100 400,100 400,800 100,800', 'is_gatefold': 'on'},
  {'corners': '100,100 400,100 400,800 100,800'},
])
def test_replacement_can_be_sent_again_after_a_mistake(
        client, any_indexer, any_added_issue, media_root, mistake):
    """A refused replacement does not reserve the cover: the form that is
    shown again can be sent."""
    client.force_login(any_indexer)
    url = _cover_url('replacement', any_added_issue, any_indexer)

    refused = _upload(client, url, **{'scan': _file(_draw_scan()),
                                      **mistake})
    assert refused.status_code == 200
    assert refused.context['upload_type'] == 'replacement'
    response = _upload(client, url, _file(_draw_scan()))

    _stored(response)
