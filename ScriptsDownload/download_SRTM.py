#!/usr/bin/python
# -*- coding: utf-8 -*-

### code David Youssefi CNES 17/04/2023
### projet : fabrication MNS CARS
### telechargement du MNT SRTM
### parametres d entree : lat, lon (en int)

import sys, os
import numpy as np

def get_srtm_tif_name(lat, lon):
    # longitude: [1, 72] == [-180, +180]
    tlon = (1+np.floor((lon+180)/5)) % 72
    tlon = 72 if tlon == 0 else tlon

    # latitude: [1, 24] == [60, -60]
    tlat = 1+np.floor((60-lat)/5)
    tlat = 24 if tlat == 25 else tlat
    print("wget https://srtm.csi.cgiar.org/wp-content/uploads/files/srtm_5x5/TIFF/srtm_%02d_%02d.zip" % (tlon, tlat))
    os.system("wget https://srtm.csi.cgiar.org/wp-content/uploads/files/srtm_5x5/TIFF/srtm_%02d_%02d.zip" % (tlon, tlat))

if __name__ == "__main__":
    lat = int(sys.argv[1])
    lon = int(sys.argv[2])
    get_srtm_tif_name(lat, lon)

