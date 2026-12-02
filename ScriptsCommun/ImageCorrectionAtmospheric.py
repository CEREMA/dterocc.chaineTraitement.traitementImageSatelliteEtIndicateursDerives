#! /usr/bin/env python
# -*- coding: utf-8 -*-

#############################################################################################################################################
# Copyright (©) CEREMA/DTerOCC/DT/OSECC  All rights reserved.                                                                               #
#############################################################################################################################################

#############################################################################################################################################
#                                                                                                                                           #
# SCRIPT QUI CORRIGE LES IMAGES ORTHO RECTIFIEES AVEC LES DONNEES ATHMOSPHERIQUE DU JOUR D'ACQUISITION                                      #
#                                                                                                                                           #
#############################################################################################################################################
"""
Nom de l'objet : ImageCorrectionAtmospheric.py
Description :
-------------
Objectif : Correction atmospherique d'une image raster
Rq : utilisation des OTB Applications : otbcli_OpticalCalibration

Date de creation : 11/03/2026
----------
Histoire :
----------
Origine : le script originel provient des fichiers get_atmospheric_parameters.py pleiades_atmospheric_correction_pipeline.py et spot6_atmospheric_correction_pipeline.py
        de Sébastien CASTETS pour le projet ORENOS 2024
11/03/2026 : Transformation en une seule application pour les images pleiades et spot6-7
-----------------------------------------------------------------------------------------------------------------------------------
Consignes d'utilisation : ce script nécessite de créer un compte sur le Climate Data Store de Copernicus : https://ads.atmosphere.copernicus.eu/
                          de valider (accepter) toutes les licences et de genérer un token du compte utilisateur dans Your profile > API Key,
                          puis créer le fichier ~/.cdsapirc contenant les lignes : url: https://cds.climate.copernicus.eu/api
                                                                                   key: ton_api_key
                        ATTENTION l'image doit avoir le nom indiqué dans le DIMAP, dans la balise <DATA_FILE_PATH>
----------------------------------------------------------------------------------------------------------------------------------
Modifications :

----------------------------------------------------------------------------------------------------------------------------------
A Reflechir/A faire :

"""

from __future__ import print_function
import os,sys,glob,argparse,string,shutil
import subprocess
from pathlib import Path
from datetime import datetime
import xml.etree.ElementTree as ET
import rasterio
import cdsapi
import math
import numpy as np
import xarray as xr

from Lib_display import bold,black,red,green,yellow,blue,magenta,cyan,endC,displayIHM
from Lib_log import timeLine
from Lib_file import removeFile
from Lib_operator import *

# debug = 0 : affichage minimum de commentaires lors de l'execution du script
# debug = 1 : affichage intermédiaire de commentaires lors de l'execution du script
# debug = 2 : affichage supérieur de commentaires lors de l'execution du script etc...
debug = 3

# Constantes application
CAMS_HOURS = [0, 3, 6, 9, 12, 15, 18, 21]
ERA_HOURS = range(24)
SENSORS_TYPE = ["SPOT6_7", "PLEIADES"]
BAND_ORDER = ["B2", "B1", "B0", "B3"]
AEROSOL_MODEL = ["noaerosol", "continental", "maritime", "urban", "desertic"]

###########################################################################################################################################
# FONCTION era5_bbox()                                                                                                                    #
###########################################################################################################################################
def era5_bbox(lat_max, lon_min, lat_min, lon_max):
    """
    # ROLE :
        Ajuste la bbox sur la grille ERA5 (~0.25°) #modif EB : 0.75
        pour garantir au moins un pixel.
    """

    #step = 0.25
    step = 0.75

    lat_max = math.ceil(lat_max / step) * step
    lat_min = math.floor(lat_min / step) * step
    lon_max = math.ceil(lon_max / step) * step
    lon_min = math.floor(lon_min / step) * step

    return lat_max, lon_min, lat_min, lon_max

###########################################################################################################################################
# FONCTION round_to_nearest_cams_hour()                                                                                                   #
###########################################################################################################################################
def round_to_nearest_cams_hour(time_str):
    """
    # ROLE :
        Convertit une heure (string) en l'heure CAMS la plus proche.

        La fonction :
        - accepte plusieurs formats d'heure
        - supprime le suffixe "Z" éventuel (format ISO)
        - arrondit l'heure au créneau CAMS le plus proche
        - retourne l'heure au format attendu par CAMS (HH:00)

    # ENTREES DE LA FONCTION :
        time_str : str
            Heure sous forme de chaîne de caractères.
            Formats acceptés :
            - "HH:MM:SS.sss"
            - "HH:MM:SS"
            - "HH:MM"
            Exemple : "10:23:45.123Z"

    # SORTIES DE LA FONCTION :
        str
            Heure arrondie au créneau CAMS le plus proche
            au format "HH:00".
            Exemple : "09:00", "12:00"

    # ERREURS :
        ValueError :
            Levée si le format d'heure n'est pas reconnu.
    """

    # 1. enlever le Z si présent
    time_str = time_str.rstrip("Z")

    # 2. parsing robuste avec plusieurs formats
    formats = [
        "%H:%M:%S.%f",
        "%H:%M:%S",
        "%H:%M"
    ]

    dt = None
    for fmt in formats:
        try:
            dt = datetime.strptime(time_str, fmt)
            break
        except ValueError:
            pass

    if dt is None:
        raise ValueError(cyan + "round_to_nearest_cams_hour() : " + bold + red + f"Format d'heure inconnu : {time_str}" + endC)

    # 3. arrondi à l'heure CAMS la plus proche
    hour_decimal = dt.hour + dt.minute / 60
    cams_hour = min(CAMS_HOURS, key=lambda x: abs(x - hour_decimal))

    # 4. retour format string CAMS
    return f"{cams_hour:02d}:00"

###########################################################################################################################################
# FONCTION round_to_nearest_era_hour()                                                                                                    #
###########################################################################################################################################
def round_to_nearest_era_hour(time_str):
    """
    # ROLE :
        Convertit une heure en chaîne de caractères vers l'heure ERA la plus proche.
        L'heure fournie peut contenir des secondes, millisecondes ou un suffixe "Z".
        La fonction arrondit ensuite l'heure au créneau disponible dans ERA_HOURS.

    # ENTREES DE LA FONCTION :
        time_str : str
            Heure sous forme de chaîne de caractères.
            Formats acceptés :
                - "HH:MM:SS.sss"
                - "HH:MM:SS"
                - "HH:MM"
            Le suffixe "Z" (format ISO UTC) est accepté.

    # SORTIES DE LA FONCTION :
        str
            Heure ERA la plus proche sous forme de chaîne
            au format "HH:00".

    # EXEMPLE :
        "10:23:45Z"  →  "10:00"  (si 10 est l'heure ERA la plus proche)

    # ERREURS :
        ValueError
            Levée si le format de l'heure n'est pas reconnu.

    """

    # 1. enlever le Z si présent
    time_str = time_str.rstrip("Z")

    # 2. parsing robuste avec plusieurs formats
    formats = [
        "%H:%M:%S.%f",
        "%H:%M:%S",
        "%H:%M"
    ]

    dt = None
    for fmt in formats:
        try:
            dt = datetime.strptime(time_str, fmt)
            break
        except ValueError:
            pass

    if dt is None:
        raise ValueError(cyan + "round_to_nearest_era_hour() : " + bold + red + f"Format d'heure inconnu : {time_str}" + endC)

    # 3. arrondi à l'heure ERA la plus proche
    hour_decimal = dt.hour + dt.minute / 60
    era_hour = min(ERA_HOURS, key=lambda x: abs(x - hour_decimal))

    # 4. retour format string ERA
    return f"{era_hour:02d}:00"

###########################################################################################################################################
# FONCTION get_era5_parameters()                                                                                                          #
###########################################################################################################################################
def get_era5_parameters(output_filepath:str,
                        date:str,
                        time_list:list[str],
                        lat_max:float, lon_min:float, lat_min:float, lon_max: float):
    """
    # ROLE :
        Télécharge des paramètres atmosphériques issus de la réanalyse ERA5
        via l'API Copernicus Climate Data Store (CDS).

        Les variables récupérées sont :
            - pression de surface
            - colonne totale d'ozone
            - colonne totale de vapeur d'eau

        Les données sont extraites pour une date, une liste d'heures et une
        zone géographique définie par une bounding box. Les données sont
        sauvegardées au format GRIB dans le fichier spécifié.

    # ENTREES DE LA FONCTION :
        output_filepath : str
            Chemin du fichier de sortie où seront enregistrées les données ERA5.

        date : str
            Date d'acquisition au format "YYYY-MM-DD".

        time_list : list[str]
            Liste des heures demandées au format ERA ("HH:MM").
            Exemple : ["09:00", "10:00", "11:00"]

        lat_max : float
            Latitude maximale de la zone d'intérêt (nord).

        lon_min : float
            Longitude minimale de la zone d'intérêt (ouest).

        lat_min : float
            Latitude minimale de la zone d'intérêt (sud).

        lon_max : float
            Longitude maximale de la zone d'intérêt (est).

    # SORTIES DE LA FONCTION :
        N.A.
        Les données ERA5 sont téléchargées et enregistrées dans le chemin
        spécifié par `output_filepath`.

    # ERREURS :
        Exception
            Affichée sur stderr si le téléchargement via l'API CDS échoue.
    """

    # Ecrire docstring
    #-----------------

    # Sélection de la variable environnement url pour ERA5 (ie cds)
    os.environ["CDSAPI_URL"] = "https://cds.climate.copernicus.eu/api"

    # Extraction de l'année, mois, jour
    date_elements = date.split("-")
    year, month, day = date_elements[0], date_elements[1], date_elements[2]

    # Récupération du dataset
    dataset = "reanalysis-era5-single-levels"
    request = {
        "product_type": ["reanalysis"],
        "variable": [
            "surface_pressure",
            "total_column_ozone",
            "total_column_water_vapour"
        ],
        "year": [year],
        "month": [month],
        "day": [day],
        "time": time_list,
        "data_format": "grib",
        "download_format": "unarchived",
        "area": [lat_max, lon_min, lat_min, lon_max]
    }
    try:
        client = cdsapi.Client()
        client.retrieve(dataset, request, target=output_filepath)
        if debug >= 3:
            print(cyan + "get_era5_parameters() : " + endC + f"Paramètres atmosphériques ERA-5 sauvegardés : {output_filepath}")
    except Exception as err:
        print(err, file=sys.stderr)
    return

###########################################################################################################################################
# FONCTION get_cams_parameters()                                                                                                          #
###########################################################################################################################################
def get_cams_parameters(output_filepath:str,
                        start_date:str, end_date:str,
                        time_list: list[str],
                        lat_max:float, lon_min:float, lat_min:float, lon_max: float):
    """
    # ROLE :
        Télécharge des paramètres atmosphériques issus de la réanalyse CAMS
        pour une zone géographique, une période et une liste d'heures données.
        #EB : attention les donnees de reanalyse ne sont pas dispo pour les acquisitions recentes => ajout des donnees forecast

        La variable récupérée est :
            - profondeur optique des aérosols à 550 nm (AOD550)

        Les données sont téléchargées via l'API Atmosphere Data Store (ADS)
        et sauvegardées au format GRIB.

    # ENTREES DE LA FONCTION :
        output_filepath : str
            Chemin du fichier de sortie où seront enregistrées les données CAMS.

        start_date : str
            Date de début de la période au format "YYYY-MM-DD".

        end_date : str
            Date de fin de la période au format "YYYY-MM-DD".

        time_list : list[str]
            Liste des heures demandées au format "HH:MM".
            Exemple : ["00:00", "03:00", "06:00"]

        lat_max : float
            Latitude maximale de la zone d'intérêt (nord).

        lon_min : float
            Longitude minimale de la zone d'intérêt (ouest).

        lat_min : float
            Latitude minimale de la zone d'intérêt (sud).

        lon_max : float
            Longitude maximale de la zone d'intérêt (est).

    # SORTIES DE LA FONCTION :
        N.A.
        Les données CAMS sont téléchargées et enregistrées dans le fichier
        spécifié par `output_filepath`.

    # ERREURS :
        Exception
            Affichée sur stderr si le téléchargement via l'API ADS échoue.
    """
    # Sélection de la variable environnement url pour CAMS (ie ads)
    os.environ["CDSAPI_URL"] = "https://ads.atmosphere.copernicus.eu/api"


    # modif EB : si date antérieure a 2026 : alors on prend la donnee de reanalyse ; sinon on prend la donnee de forecast
    if end_date < "2026-01-01":
        # Ecrire docstring
        #-----------------
        dataset = "cams-global-reanalysis-eac4"
        request = {
            "variable": "total_aerosol_optical_depth_550nm",
            "date": [start_date + "/" + end_date],
            "time": time_list,
            "data_format": "grib",
            "area": [lat_max, lon_min, lat_min, lon_max]
        }

    else:
        dataset = "cams-global-atmospheric-composition-forecasts"
        request = {
            "variable": "total_aerosol_optical_depth_550nm",
            "date": [start_date + "/" + end_date],
            "time": time_list,
            "leadtime_hour": "0",
            "type": "analysis",
            "format": "grib",
            "area": [lat_max, lon_min, lat_min, lon_max]
        }


    try:
        client = cdsapi.Client()
        client.retrieve(dataset, request, target=output_filepath)
        if debug >= 3:
            print(cyan + "get_cams_parameters() : " + endC + f"Paramètres atmosphériques CAMS sauvegardés : {output_filepath}")
    except Exception as err:
        print(err, file=sys.stderr)
    return


###########################################################################################################################################
# FONCTION read_atmospheric_data()                                                                                                        #
###########################################################################################################################################
def read_atmospheric_data(era_filepath, cams_filepath):
    """
    # ROLE :
        Lit les données atmosphériques issues des fichiers ERA5 et CAMS,
        convertit les variables dans les unités nécessaires puis calcule
        les moyennes spatiales sur la zone d'intérêt.

        Les paramètres atmosphériques extraits sont :
            - pression de surface
            - vapeur d'eau totale en colonne
            - ozone total en colonne
            - profondeur optique des aérosols à 550 nm

    # ENTREES DE LA FONCTION :
        era_filepath : str
            Chemin vers le fichier contenant les données ERA5
            (pression de surface, vapeur d'eau, ozone).

        cams_filepath : str
            Chemin vers le fichier contenant les données CAMS
            (profondeur optique des aérosols).

    # SORTIES DE LA FONCTION :
        pressure_mean : float
            Pression de surface moyenne sur la zone (hPa).

        water_mean : float
            Vapeur d'eau totale moyenne sur la zone (g/cm²).

        ozone_mean : float
            Ozone total moyen sur la zone (cm-atm).

        aod_mean : float
            Profondeur optique des aérosols à 550 nm moyenne.

    # TRAITEMENTS REALISES :
        - lecture des fichiers avec xarray
        - conversion des unités :
            sp   → hPa
            tcwv → g/cm²
            tco3 → cm-atm
        - calcul des moyennes spatiales (latitude, longitude)

    """

    # Lecture des données
    era = xr.open_dataset(era_filepath)
    cams = xr.open_dataset(cams_filepath)

    # Conversion des paramètres atmosphériques
    # Conversion pression
    pressure_hpa = era['sp'] / 100.0

    # Conversion vapeur d'eau
    water_vapour_gcm2 = era['tcwv'] * 0.1

    # Conversion ozone
    ozone_cmatm = era['tco3'] / 4.308e-3

    # Epaisseur optique
    aod_550 = cams['aod550']

    # =====================
    # Moyennes spatiales
    # =====================
    pressure_mean = pressure_hpa.mean(dim=('latitude', 'longitude')).values.item()
    water_mean    = water_vapour_gcm2.mean(dim=('latitude', 'longitude')).values.item()
    ozone_mean    = ozone_cmatm.mean(dim=('latitude', 'longitude')).values.item()
    aod_mean      = aod_550.mean(dim=('latitude', 'longitude')).values.item()

    if debug >= 3:
        # Nombre d'observation
        print(cyan + "read_atmospheric_data() : " + endC + "=== Données atmosphériques extraites : ===")
        print(cyan + "read_atmospheric_data() : " + endC + "Nombre observation CAMS :", cams.sizes)
        print(cyan + "read_atmospheric_data() : " + endC + "Nombre observations ERA : ", era.sizes)
        print(cyan + "read_atmospheric_data() : " + endC + f"Pression moyenne (hPa)        : {pressure_mean:.2f}")
        print(cyan + "read_atmospheric_data() : " + endC + f"Vapeur d'eau moyenne (g/cm²) : {water_mean:.3f}")
        print(cyan + "read_atmospheric_data() : " + endC + f"Ozone moyen (cm-atm)         : {ozone_mean:.3f}")
        print(cyan + "read_atmospheric_data() : " + endC + f"AOD 550 nm moyenne           : {aod_mean:.3f}")

    return pressure_mean, water_mean, ozone_mean, aod_mean

###########################################################################################################################################
# FONCTION extract_dimap_metadata()                                                                                                       #
###########################################################################################################################################
def extract_dimap_metadata(dimap_path:Path):
    """
    # ROLE :
        Extrait certaines métadonnées d'un fichier DIMAP (XML) associé
        à une image satellite.

        Les informations récupérées sont :
            - la date d'acquisition
            - l'heure d'acquisition
            - la bounding box de l'image (calculée à partir du footprint)

    # ENTREES DE LA FONCTION :
        dimap_path : Path
            Chemin vers le fichier DIMAP (.XML) contenant les métadonnées
            de l'image.

    # SORTIES DE LA FONCTION :
        metadata : dict
            Dictionnaire contenant les métadonnées extraites :

            {
                "date": str,        # date d'acquisition (YYYY-MM-DD)
                "time": str,        # heure d'acquisition
                "bbox": {
                    "lat_max": float,
                    "lat_min": float,
                    "lon_max": float,
                    "lon_min": float
                }
            }

    # TRAITEMENTS REALISES :
        - lecture du fichier XML DIMAP
        - extraction de la date et heure d'acquisition
        - récupération des vertices du footprint
        - calcul de la bounding box (min/max latitudes et longitudes)

    """

    # Lecture du DIMAP
    tree = ET.parse(dimap_path)
    root = tree.getroot()
    metadata = {}

    # Extraction de la date et heure d'acquisition
    imaging_date = root.find(".//IMAGING_DATE").text
    imaging_time = root.find(".//IMAGING_TIME").text

    metadata["date"] = imaging_date
    metadata["time"] = imaging_time

    # Extraction de la bounding box
    # Chercher les vertices du footprint
    vertices = root.findall(".//Dataset_Extent/Vertex")

    lats = []
    lons = []

    for vertex in vertices:
        lat = float(vertex.find("LAT").text)
        lon = float(vertex.find("LON").text)

        lats.append(lat)
        lons.append(lon)

    if lats and lons:
        metadata['bbox'] = {
            'lat_max': max(lats),
            'lat_min': min(lats),
            'lon_max': max(lons),
            'lon_min': min(lons)
        }

    return metadata

###########################################################################################################################################
# FONCTION extract_dimap_radiometric_coefficient_spot6()                                                                                  #
###########################################################################################################################################
def extract_dimap_radiometric_coefficient_spot6(dimap_path:Path):
    """
    # ROLE :
        Extrait les coefficients radiométriques d'un fichier DIMAP d'une
        image satellite SPOT-6. Ces coefficients permettent de convertir
        les valeurs numériques de l'image (DN : Digital Number) en
        radiance au sommet de l'atmosphère (TOA radiance).

        Les coefficients récupérés pour chaque bande sont :
            - gain
            - biais (bias)

    # ENTREES DE LA FONCTION :
        dimap_path : Path
            Chemin vers le fichier DIMAP (.XML) contenant les métadonnées
            radiométriques de l'image.

    # SORTIES DE LA FONCTION :
        radiance_coeff : dict
            Dictionnaire contenant les coefficients de conversion DN → radiance
            pour chaque bande.

            Format du dictionnaire :

            {
                "B1": {"Gain": float, "Bias": float},
                "B2": {"Gain": float, "Bias": float},
                "B3": {"Gain": float, "Bias": float},
                ...
            }

    # TRAITEMENTS REALISES :
        - lecture du fichier XML DIMAP
        - extraction des balises Band_Radiance
        - récupération du gain et du biais pour chaque bande
        - construction d'un dictionnaire de coefficients

    """

    # Lecture du DIMAP
    tree = ET.parse(dimap_path)
    root = tree.getroot()

    # Gains / biais pour passer en radiance à partir de DN
    band_radiance = root.findall(".//Band_Radiance")
    radiance_coeff = {}
    for band in band_radiance:
        band_id = band.find("BAND_ID").text
        gain = band.find("GAIN").text
        bias = band.find("BIAS").text
        radiance_coeff[band_id] = {"Gain" : float(gain),
                                   "Bias" : float(bias)}

    return radiance_coeff

###########################################################################################################################################
# FONCTION extract_solar_illu_coefficient()                                                                                               #
###########################################################################################################################################
def extract_solar_illu_coefficient(dimap_path:Path):
    """
    # ROLE :
        Extrait les coefficients d'irradiance solaire par bande à partir
        d'un fichier DIMAP associé à une image satellite.

        Ces coefficients correspondent à l'irradiance solaire
        extraterrestre (ESUN) utilisée dans la conversion radiométrique
        permettant de passer de la radiance TOA à la réflectance TOA.

    # ENTREES DE LA FONCTION :
        dimap_path : Path
            Chemin vers le fichier DIMAP (.XML) contenant les métadonnées
            de l'image satellite.

    # SORTIES DE LA FONCTION :
        solar_coeff : dict
            Dictionnaire contenant les valeurs d'irradiance solaire pour
            chaque bande spectrale.

            Format du dictionnaire :

            {
                "B1": {"Value": float},
                "B2": {"Value": float},
                "B3": {"Value": float},
                ...
            }

    # TRAITEMENTS REALISES :
        - lecture du fichier XML DIMAP
        - extraction des balises Band_Solar_Irradiance
        - récupération de la valeur d'irradiance solaire pour chaque bande
        - stockage dans un dictionnaire

    """
    # Lecture du DIMAP
    tree = ET.parse(dimap_path)
    root = tree.getroot()

    # Valeur d'irradiance solaire par bande
    band_radiance = root.findall(".//Band_Solar_Irradiance")
    solar_coeff = {}
    for band in band_radiance:
        band_id = band.find("BAND_ID").text
        value = band.find("VALUE").text
        solar_coeff[band_id] = {"Value" : float(value)}

    return solar_coeff

###########################################################################################################################################
# FONCTION create_solar_txtfile()                                                                                                         #
###########################################################################################################################################
def create_solar_txtfile(solar_coefficients, output_dir, band_order=BAND_ORDER):
    """
    # ROLE :
        Génère le fichier "solarillumination.txt" contenant les valeurs
        d’irradiance solaire par bande spectrale. Ce fichier est utilisé
        par certaines applications de la chaîne de traitement OTB pour
        effectuer la conversion radiométrique.

        Les coefficients sont extraits des métadonnées DIMAP et réordonnés
        selon l'ordre des bandes du capteur.

    # ENTREES DE LA FONCTION :
        solar_coefficients : dict
            Dictionnaire contenant les coefficients d’irradiance solaire
            par bande.

            Exemple :
            {
                "B1": {"Value": float},
                "B2": {"Value": float},
                ...
            }

        output_dir : str
            Répertoire de sortie où sera créé le sous-dossier
            "solarillumination" contenant le fichier texte.

        band_order : list[str]
            Ordre des bandes du capteur utilisé pour écrire les
            coefficients dans le fichier.

    # SORTIES DE LA FONCTION :
        solar_filepath : str
            Chemin vers le fichier "solarillumination.txt" généré.

    # TRAITEMENTS REALISES :
        - extraction des valeurs d’irradiance solaire par bande
        - réorganisation selon l'ordre des bandes du capteur
        - création du répertoire de sortie si nécessaire
        - écriture du fichier texte au format attendu par OTB

    """

    # Calcul des irradiances par bande
    solar_values = []

    for band in band_order:
        V = solar_coefficients[band]["Value"]
        solar_values.append(V)

    # Création fichier de sortie
    output_dir_solar = os.path.join(output_dir, "solarillumination")
    os.makedirs(output_dir_solar, exist_ok=True)
    solar_filepath = os.path.join(output_dir_solar, "solarillumination.txt")

    # Ecriture dans le fichier txt
    with open(solar_filepath, "w") as f:
        f.write(" : ".join([f"{v:.6f}" for v in solar_values]) + "\n")
        f.write(" : ".join([f"{v:.6f}" for v in solar_values]) + "\n")

    return solar_filepath

###########################################################################################################################################
# FONCTION extract_dimap_radiometric_coefficient_pleiades()                                                                               #
###########################################################################################################################################
def extract_dimap_radiometric_coefficient_pleiades(dimap_path:Path):
    """
    # ROLE :
        Extrait les coefficients radiométriques d'un fichier DIMAP associé
        à une image du capteur Pléiades.

        La fonction récupère les coefficients permettant les conversions
        entre les différentes représentations radiométriques :
            - réflectance
            - radiance
            - digital number (DN)

        La fonction vérifie que l'image est fournie au niveau de traitement
        radiométrique "REFLECTANCE".

    # ENTREES DE LA FONCTION :
        dimap_path : Path
            Chemin vers le fichier DIMAP (.XML) contenant les métadonnées
            radiométriques de l'image.

    # SORTIES DE LA FONCTION :
        reflectance_coeff : dict
            Dictionnaire contenant les coefficients permettant la conversion
            vers la réflectance TOA.

            Format :
            {
                "B1": {"Gain": float, "Bias": float},
                "B2": {"Gain": float, "Bias": float},
                ...
            }

        radiance_coeff : dict
            Dictionnaire contenant les coefficients permettant la conversion
            vers la radiance TOA.

        dn_coeff : dict
            Dictionnaire contenant les coefficients permettant la conversion
            vers les valeurs numériques brutes (Digital Number).

    # TRAITEMENTS REALISES :
        - lecture du fichier XML DIMAP
        - vérification du niveau de traitement radiométrique
        - extraction des balises :
            Band_Reflectance
            Band_Radiance
            Band_Digital_Number
        - récupération des coefficients gain et bias pour chaque bande

    # ERREURS :
        ValueError
            Levée si le produit n'est pas fourni au niveau radiométrique
            "REFLECTANCE".
    """

    # Lecture du DIMAP
    tree = ET.parse(dimap_path)
    root = tree.getroot()
    processing_level = root.find(".//RADIOMETRIC_PROCESSING").text

    if processing_level != "REFLECTANCE" and processing_level != "BASIC":
        raise ValueError(cyan + "extract_dimap_radiometric_coefficient_pleiades() : " + bold + red + "Image pas en réflectance, code à adapter pour ce cas" + endC)

    # Init Coeff
    radiance_coeff = {}
    reflectance_coeff = {}
    dn_coeff = {}

    # Gains / biais pour passer en radiance
    band_radiance = root.findall(".//Band_Radiance")

    for band in band_radiance:
        band_id = band.find("BAND_ID").text
        gain = band.find("GAIN").text
        bias = band.find("BIAS").text
        radiance_coeff[band_id] = {"Gain" : float(gain),
                                   "Bias" : float(bias)}

    if processing_level == "REFLECTANCE" :
        # Gains / biais pour passer en reflectance [0, 1]
        band_reflectance = root.findall(".//Band_Reflectance")
        for band in band_reflectance:
            band_id = band.find("BAND_ID").text
            gain = band.find("GAIN").text
            bias = band.find("BIAS").text
            reflectance_coeff[band_id] = {"Gain" : float(gain),
                                          "Bias" : float(bias)}

        # Gains / biais pour passer en digital number
        band_dn = root.findall(".//Band_Digital_Number")
        for band in band_dn:
            band_id = band.find("BAND_ID").text
            gain = band.find("GAIN").text
            bias = band.find("BIAS").text
            dn_coeff[band_id] = {"Gain" : float(gain),
                                 "Bias" : float(bias)}

    return reflectance_coeff, radiance_coeff, dn_coeff

###########################################################################################################################################
# FONCTION convert_XS_reflectance()                                                                                                       #
###########################################################################################################################################
def convert_XS_reflectance(input_raster, output_dir, reflectance_coeff, radiance_coeff, dn_coeff):
    """
    # ROLE :
        Convertit un raster multispectral fourni en réflectance TOA
        (Rho) en raster de Digital Numbers (DN) utilisable pour traitement
        ou calibration ultérieure.

        La conversion se fait en trois étapes :
            1. Rho' → Rho (application des coefficients de réflectance)
            2. Rho → Radiance (application des coefficients de radiance)
            3. Radiance → Digital Numbers (DN) (application des coefficients DN)

        Les valeurs sont ensuite clipées dans la plage valide des DN
        (04095) et le raster est sauvegardé dans le répertoire de sortie.

    # ENTREES DE LA FONCTION :
        input_raster : str
            Chemin vers le raster multispectral d'entrée en réflectance.

        output_dir : str
            Répertoire où sera enregistré le raster converti en DN.

        reflectance_coeff : dict
            Coefficients pour passer de Rho' → Rho.
            Format : {"B1": {"Gain": float, "Bias": float}, ...}

        radiance_coeff : dict
            Coefficients pour passer de Rho → Radiance.
            Format : {"B1": {"Gain": float, "Bias": float}, ...}

        dn_coeff : dict
            Coefficients pour passer de Radiance → DN.
            Format : {"B1": {"Gain": float, "Bias": float}, ...}

    # SORTIES DE LA FONCTION :
        dn_raster_filepath : str
            Chemin complet vers le raster converti en Digital Numbers
            et sauvegardé sur disque.

    # TRAITEMENTS REALISES :
        - lecture du raster en utilisant rasterio
        - application des coefficients de conversion pour chaque bande
        - clip des valeurs entre 0 et 4095
        - conservation des valeurs nodata
        - sauvegarde du raster en uint16 compatible DN
    """

    # Conversion en digital numbers
    refl_gains = np.array([v['Gain'] for v in reflectance_coeff.values()])
    refl_biases = np.array([v['Bias'] for v in reflectance_coeff.values()])

    rad_gains = np.array([v['Gain'] for v in radiance_coeff.values()])
    rad_biases = np.array([v['Bias'] for v in radiance_coeff.values()])

    dn_gains = np.array([v['Gain'] for v in dn_coeff.values()])
    dn_biases = np.array([v['Bias'] for v in dn_coeff.values()])

    with rasterio.open(input_raster)as src:
        raster = src.read()
        nodata = 0
        profile = src.profile

        nodata_mask = raster == nodata

        # RHO' -> RHO
        rho = raster / refl_gains[:, None, None] + refl_biases[:, None, None]

        # RHO -> Radiance L
        L = rho / rad_gains[:, None, None] + rad_biases[:, None, None]

        # Radiance -> DN
        DN = L / dn_gains[:, None, None] + dn_biases[:, None, None]

    # Export du raster en Digital numbers
    profile.update(
        dtype=rasterio.uint16,
    )
    # Clip entre 0 et 4095 pour avoir vraie plage de données DN
    DN = np.clip(DN, 0, 4095)
    DN[nodata_mask] = nodata
    dn_raster_filepath = os.path.join(output_dir, os.path.basename(input_raster))
    with rasterio.open(dn_raster_filepath, 'w', **profile) as dst:
        dst.write(DN)
        if debug >= 3:
            print(cyan + "convert_XS_reflectance() : " + endC + " Sauvegarde raster DN :", dn_raster_filepath)

    return dn_raster_filepath

###########################################################################################################################################
# FONCTION create_gainbias_txtfile()                                                                                                      #
###########################################################################################################################################
def create_gainbias_txtfile(dn_coefficients, output_dir, sensor_type="PLEIADES", band_order=BAND_ORDER):
    """
    # ROLE :
        Génère le fichier "gainbias.txt" contenant les coefficients
        de conversion DN pour chaque bande, adapté au capteur
        spécifié (ex : Pleiades). Ce fichier est utilisé par OTB
        pour la calibration radiométrique.

        La fonction ajuste les coefficients en fonction du capteur :
            - pour PLEIADES : inversion du gain et recalcul du biais
            - pour d'autres capteurs : coefficients utilisés tels quels

    # ENTREES DE LA FONCTION :
        dn_coefficients : dict
            Dictionnaire contenant les coefficients DN pour chaque bande.
            Format attendu :
            {
                "B1": {"Gain": float, "Bias": float},
                "B2": {"Gain": float, "Bias": float},
                ...
            }

        output_dir : str
            Répertoire où sera créé le sous-dossier "gainbias" contenant
            le fichier texte.

        sensor_type : str, optionnel
            Type de capteur ("PLEIADES" par défaut). Détermine la façon
            dont les coefficients sont adaptés pour OTB.

        band_order : list[str], optionnel
            Ordre des bandes à respecter dans le fichier texte.
            Par défaut, utilise la variable BAND_ORDER.

    # SORTIES DE LA FONCTION :
        gainbias_filepath : str
            Chemin vers le fichier "gainbias.txt" généré.
    """

    # Calcul des gains et des biais pour chaque bande
    gain_values = []
    bias_values = []

    for band in band_order:
        G = dn_coefficients[band]["Gain"]
        B = dn_coefficients[band]["Bias"]

        gain_out = G
        bias_out = B

        if sensor_type =="PLEIADES" :
            gain_out = 1.0 / G
            bias_out = -G * B

        gain_values.append(gain_out)
        bias_values.append(bias_out)

    # Création fichier de sortie
    output_dir_gainbias = os.path.join(output_dir, "gainbias")
    os.makedirs(output_dir_gainbias, exist_ok=True)
    gainbias_filepath = os.path.join(output_dir_gainbias, "gainbias.txt")

    # Ecriture dans le fichier txt
    with open(gainbias_filepath, "w") as f:
        f.write(" : ".join([f"{v:.6f}" for v in gain_values]) + "\n")
        f.write(" : ".join([f"{v:.6f}" for v in bias_values]) + "\n")

    return gainbias_filepath

###########################################################################################################################################
# FONCTION process_spot6_atmospheric_correction()                                                                                         #
###########################################################################################################################################
def process_spot6_atmospheric_correction(input_filepath:str, output_raster:str, aerosol_model:str="continental", ram_otb:int=256):
    """
    # ROLE :
        Effectue la correction atmosphérique d'une image SPOT-6 ou SPOT-7
        en utilisant les coefficients radiométriques du DIMAP, les données
        atmosphériques ERA5 et CAMS, et l'outil OTB (OpticalCalibration).

        La correction produit une image en réflectance top-of-atmosphere (TOA)
        ou TOC (Top of Canopy) selon le niveau choisi.

    # ENTREES DE LA FONCTION :
        input_filepath : str
            Chemin vers le raster multispectral brut SPOT-6 ou SPOT-7 à corriger.

        output_raster : str
            Chemin complet où sera sauvegardé le raster corrigé.

        aerosol_model : str, optionnel
            Type de modèle d'aérosol à utiliser dans la correction atmosphérique.
            Par défaut : "continental".
            Exemples : "continental", "maritime", "urban", ...

        ram_otb : int, optionnel
            Quantité de RAM (en Mo) allouée pour l'exécution des applications OTB.
            Par défaut : 256 Mo.

    # SORTIES DE LA FONCTION :
        output_raster : str
            Chemin vers l'image corrigée générée par OTB.

    # TRAITEMENTS REALISES :
        1. Vérification et préparation du dossier de sortie.
        2. Recherche et lecture du fichier DIMAP correspondant à l'image.
        3. Extraction des métadonnées (date, heure, bbox).
        4. Extraction des coefficients radiométriques (gain/biais) et génération
           des fichiers texte pour OTB (gainbias.txt et solarillumination.txt).
        5. Téléchargement des données atmosphériques :
            - ERA5 : pression, vapeur d'eau, ozone
            - CAMS : profondeur optique des aérosols (AOD 550 nm)
        6. Lecture et calcul des moyennes spatiales des paramètres atmosphériques.
        7. Exécution de la correction atmosphérique via OTB `otbcli_OpticalCalibration`
           en appliquant les coefficients et paramètres téléchargés.

    # ERREURS POSSIBLES :
        - FileNotFoundError : si aucun fichier DIMAP correspondant n’est trouvé
        - ValueError : si le nom de fichier ou le type d'image n'est pas supporté
        - Erreurs OTB : si la commande `otbcli_OpticalCalibration` échoue
    """

    if debug >= 2:
        print(endC)
        print(cyan + "process_spot6_atmospheric_correction() : " + bold + green + "Gestion données d'entrée" + endC)
        print(endC)
        print(cyan + "process_spot6_atmospheric_correction() : " + endC + f"- Image à corriger : {input_filepath}")

    # MAJ dossier de sortie
    output_dir = os.path.dirname(output_raster) + os.sep + os.path.splitext(os.path.basename(output_raster))[0]
    os.makedirs(output_dir, exist_ok=True)

    # Recherche du fichier dimap correspondant
    tif_path = Path(input_filepath)

    if os.path.basename(input_filepath).startswith("IMG_SPOT6_MS"):
        dimap_path = list(tif_path.parent.glob("DIM_SPOT6_MS*.XML"))[0]
    elif os.path.basename(input_filepath).startswith("IMG_S6X"):
        dimap_path = list(tif_path.parent.glob("DIM_S6X*.XML"))[0]
    elif os.path.basename(input_filepath).startswith("IMG_SPOT6_P"):
        dimap_path = list(tif_path.parent.glob("DIM_SPOT6_P*.XML"))[0]
    elif os.path.basename(input_filepath).startswith("IMG_S6P"):
        dimap_path = list(tif_path.parent.glob("DIM_S6P*.XML"))[0]
    else:
         raise ValueError(cyan + "process_spot6_atmospheric_correction() : " + bold + red + "- Nom de fichier non pris en compte." + endC)

    if not dimap_path:
            raise FileNotFoundError(cyan + "process_spot6_atmospheric_correction() : " + bold + red + f"- Aucun fichier DIMAP trouvé dans {tif_path.parent}" + endC)
    else:
        if debug >= 2:
            print(cyan + "process_spot6_atmospheric_correction() : " + endC + f"- Fichier DIMAP correspondant : {dimap_path}")

    # -------------------------------------------- #
    # Extraction metadata                          #
    # -------------------------------------------- #
    metadata = extract_dimap_metadata(dimap_path)
    if debug >= 2:
        print(cyan + "process_spot6_atmospheric_correction() : " + str(metadata) + endC)

    if os.path.basename(input_filepath).startswith("IMG_SPOT6_MS"):
        # Extraction des coefficients radiométriques
        radiance_coeff = extract_dimap_radiometric_coefficient_spot6(dimap_path)

        # Création fichier des gains et biais pour otb
        gainbias_txt_filepath = create_gainbias_txtfile(radiance_coeff, output_dir, sensor_type="SPOT6_7")
        if debug >= 2:
            print(cyan + "process_spot6_atmospheric_correction() : " + endC + f"- Fichier des gains et biais créé : {gainbias_txt_filepath}")

        # Extraction des coefficients radiométriques
        solar_coeff = extract_solar_illu_coefficient(dimap_path)

        # Création fichier des gains et biais pour otb
        solar_txt_filepath = create_solar_txtfile(solar_coeff, output_dir)
        if debug >= 2:
            print(cyan + "process_spot6_atmospheric_correction() : " + endC + f"- Fichier des irradiances créé : {solar_txt_filepath}")

    # -------------------------------------------- #
    # Données atmosphériques                       #
    # -------------------------------------------- #
    if debug >= 2:
        print(endC)
        print(cyan + "process_spot6_atmospheric_correction() : " + bold + green + "Téléchargement des données atmosphériques" + endC)
        print(endC)

    # Chemin
    atmospheric_data_folder = os.path.join(output_dir, "atmospheric_data")
    os.makedirs(atmospheric_data_folder, exist_ok=True)
    era_filepath = os.path.join(atmospheric_data_folder, "era5_data.grib")
    cams_filepath = os.path.join(atmospheric_data_folder, "cams_data.grib")

    # Paramètres
    date = metadata["date"]
    time = metadata["time"]
    time_era = round_to_nearest_era_hour(time)
    time_cams = round_to_nearest_cams_hour(time)
    lat_max, lat_min, lon_max, lon_min = metadata["bbox"].values()

    # Ajustement bbox ERA5/CAMS
    lat_max, lon_min, lat_min, lon_max = era5_bbox(lat_max, lon_min, lat_min, lon_max)

    # Téléchargement des données depuis CDS et ADS
    get_era5_parameters(era_filepath,date, time_era, lat_max, lon_min, lat_min, lon_max)
    get_cams_parameters(cams_filepath, date, date, time_cams, lat_max, lon_min, lat_min, lon_max)

    # Lecture des données atmosphériques
    pressure_hpa, water_vapour_gcm2, ozone_cmatm, aod_550 = read_atmospheric_data(era_filepath, cams_filepath)

    # -------------------------------------------- #
    # Correction atmosphérique par appel otb       #
    # -------------------------------------------- #
    if debug >= 2:
        print(endC)
        print(cyan + "process_spot6_atmospheric_correction() : " + bold + green + "Correction atmosphérique de l'image initiale" + endC)
        print(endC)

    # Commande OTB - OpticalCalibration
    command = [
        "otbcli_OpticalCalibration",
        "-in", input_filepath,
        "-level", "toc",
        "-out", output_raster,"uint16",
        "-milli", "true",
        "-clamp", "false",
        "-atmo.aerosol", aerosol_model,
        "-atmo.oz", str(ozone_cmatm),
        "-atmo.wa", str(water_vapour_gcm2),
        "-atmo.pressure", str(pressure_hpa),
        "-atmo.opt", str(aod_550),
    ]
    if ram_otb > 0:
        command.append("-ram %d")
        command.append(str(ram_otb))
        command += " -ram %d" %(ram_otb)

    if debug >= 3:
        print(" ".join(command))

    # Exécution de la commande de correction
    result = subprocess.run(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if result.returncode != 0:
        raise NameError(cyan + "process_spot6_atmospheric_correction() : " + bold + red + "An error occured during otbcli_OpticalCalibration command. See error message above." + endC)

    return output_raster

###########################################################################################################################################
# FONCTION process_pleiades_atmospheric_correction()                                                                                      #
###########################################################################################################################################
def process_pleiades_atmospheric_correction(input_filepath:str, output_raster:str, aerosol_model:str="continental", ram_otb:int=256):
    """
    # ROLE :
        Effectue la correction atmosphérique d'une image Pléiades
        (Pléiades-1A ou Pléiades-1B) en utilisant les métadonnées DIMAP,
        les coefficients radiométriques, les données atmosphériques ERA5 et CAMS,
        et l'outil OTB `otbcli_OpticalCalibration`.

        La correction produit un raster corrigé en TOC (Top Of Canopy)
        ou TOA (Top Of Atmosphere) selon le niveau choisi.

    # ENTREES DE LA FONCTION :
        input_filepath : str
            Chemin vers le raster multispectral brut Pléiades à corriger.

        output_raster : str
            Chemin complet vers l'image corrigée à générer.

        aerosol_model : str, optionnel
            Type de modèle d'aérosol à utiliser dans la correction atmosphérique.
            Par défaut : "continental". Exemples : "continental", "maritime", "urban", ...

        ram_otb : int, optionnel
            Quantité de RAM (en Mo) allouée pour l'exécution des applications OTB.
            Par défaut : 256 Mo.

    # SORTIES DE LA FONCTION :
        output_raster : str
            Chemin vers le raster corrigé produit par OTB.

    # TRAITEMENTS REALISES :
        1. Préparation du répertoire de sortie.
        2. Recherche et lecture du fichier DIMAP correspondant.
        3. Extraction des métadonnées (date, heure, bbox) depuis le DIMAP.
        4. Extraction des coefficients radiométriques (Reflectance, Radiance, DN)
           et conversion du raster en Digital Numbers.
        5. Copie du fichier DIMAP dans le dossier de sortie.
        6. Création des fichiers texte OTB :
           - gainbias.txt pour les coefficients DN
        7. Téléchargement des données atmosphériques :
           - ERA5 : pression, vapeur d’eau, ozone
           - CAMS : profondeur optique des aérosols (AOD 550 nm)
        8. Lecture et calcul des moyennes spatiales des paramètres atmosphériques.
        9. Exécution de la correction atmosphérique via OTB
           en appliquant les coefficients et paramètres téléchargés.

    # ERREURS POSSIBLES :
        - FileNotFoundError : si aucun fichier DIMAP n’est trouvé
        - KeyError / ValueError : si les métadonnées ou coefficients sont manquants
        - Erreurs OTB : si la commande `otbcli_OpticalCalibration` échoue
    """

    if debug >= 2:
        print(endC)
        print(cyan + "process_pleiades_atmospheric_correction() : " + bold + green + "Gestion données d'entrée" + endC)
        print(endC)
        print(cyan + "process_pleiades_atmospheric_correction() : " + endC + f"- Image à corriger : {input_filepath}")

    # MAJ dossier de sortie
    output_dir = os.path.dirname(output_raster) + os.sep + os.path.splitext(os.path.basename(output_raster))[0]
    os.makedirs(output_dir, exist_ok=True)

    # Recherche du fichier dimap + RPC correspondant (s'il existe)
    tif_path = Path(input_filepath)
    dimap_path = list(tif_path.parent.glob("DIM_*.XML"))[0]
    RPC_files = list(tif_path.parent.glob("RPC_*.XML"))
    if RPC_files:
        RPC_path = RPC_files[0]
    else:
        RPC_path = None

    if not dimap_path:
            raise FileNotFoundError(cyan + "process_pleiades_atmospheric_correction() : " + bold + red + f"- Aucun fichier DIMAP trouvé dans {tif_path.parent}" + endC)
    else:
        if debug >= 2:
            print(cyan + "process_pleiades_atmospheric_correction() : " + endC + f"- Fichier DIMAP correspondant : {dimap_path}")

    if RPC_path is None:
        print(cyan + "process_pleiades_atmospheric_correction() : " + endC + f"- Aucun fichier RPC trouvé dans {tif_path.parent}" + endC)

    # -------------------------------------------- #
    # Extraction metadata                          #
    # -------------------------------------------- #
    metadata = extract_dimap_metadata(dimap_path)

    # -------------------------------------------- #
    # Conversion en Digital Number                 #
    # -------------------------------------------- #
    # Extraction des coefficients radiométriques
    reflectance_coeff, radiance_coeff, dn_coeff = extract_dimap_radiometric_coefficient_pleiades(dimap_path)

    if reflectance_coeff != {} and dn_coeff  != {} :
        sensor_type = "PLEIADES"
        # Conversion de la réflectance en digital numbers
        dn_raster_filepath = convert_XS_reflectance(input_filepath, output_dir, reflectance_coeff, radiance_coeff, dn_coeff)
    else :
        sensor_type = "PLEIADES_NO_REFECTANCE"
        dn_raster_filepath = input_filepath
        dn_coeff = radiance_coeff

    # Copie du dimap dans le même dossier que le raster en digital numbers
    dimap_copy = os.path.join(output_dir, os.path.basename(dimap_path))
    shutil.copy2(dimap_path, dimap_copy)
    if debug >= 2:
        print(cyan + "process_pleiades_atmospheric_correction() : " + endC + f"- Copie du dimap : {dimap_copy}")

    # ajout EB : Copie du RPC dans le même dossier que le raster (s'il existe)
    if RPC_path is not None:
        RPC_copy = os.path.join(output_dir, os.path.basename(RPC_path))
        shutil.copy2(RPC_path, RPC_copy)
        if debug >= 2:
            print(cyan + "process_pleiades_atmospheric_correction() : " + endC + f"- Copie du RPC : {RPC_copy}")

    # Création fichier des gains et biais pour otb
    gainbias_txt_filepath = create_gainbias_txtfile(dn_coeff, output_dir, sensor_type)
    if debug >= 2:
        print(cyan + "process_pleiades_atmospheric_correction() : " + endC + f"- Fichier des gains et biais créé : {gainbias_txt_filepath}")

    # -------------------------------------------- #
    # Données atmosphériques                       #
    # -------------------------------------------- #
    if debug >= 2:
        print(endC)
        print(cyan + "process_pleiades_atmospheric_correction() : " + bold + green + "Téléchargement des données atmosphériques" +endC)
        print(endC)

    # Chemin
    atmospheric_data_folder = os.path.join(output_dir, "atmospheric_data")
    os.makedirs(atmospheric_data_folder, exist_ok=True)
    era_filepath = os.path.join(atmospheric_data_folder, "era5_data.grib")
    cams_filepath = os.path.join(atmospheric_data_folder, "cams_data.grib")

    # Paramètres
    date = metadata["date"]
    time = metadata["time"]
    time_cams = round_to_nearest_cams_hour(time)
    lat_max, lat_min, lon_max, lon_min = metadata["bbox"].values()

    # Ajustement bbox ERA5/CAMS
    lat_max, lon_min, lat_min, lon_max = era5_bbox(lat_max, lon_min, lat_min, lon_max)

    # Téléchargement des données depuis CDS et ADS
    get_era5_parameters(era_filepath,date, time, lat_max, lon_min, lat_min, lon_max)
    get_cams_parameters(cams_filepath, date, date, time_cams, lat_max, lon_min, lat_min, lon_max)

    # Lecture des données atmosphériques
    pressure_hpa, water_vapour_gcm2, ozone_cmatm, aod_550 = read_atmospheric_data(era_filepath, cams_filepath)
    if debug >= 3:
        print(cyan + "process_pleiades_atmospheric_correction() : " + endC + f"Données atmosphériques:")
        print(cyan + "process_pleiades_atmospheric_correction() : " + endC + f"- pressure     : {pressure_hpa} hpa")
        print(cyan + "process_pleiades_atmospheric_correction() : " + endC + f"- water vapour : {water_vapour_gcm2} gcm2")
        print(cyan + "process_pleiades_atmospheric_correction() : " + endC + f"- ozone        : {ozone_cmatm} cm-atm")
        print(cyan + "process_pleiades_atmospheric_correction() : " + endC + f"- aod at 550nm : {aod_550}")
        print(cyan + "process_pleiades_atmospheric_correction() : " + endC + f"- aerosol      : {aerosol_model}")

    # -------------------------------------------- #
    # Correction atmosphérique par appel otb       #
    # -------------------------------------------- #
    if debug >= 2:
        print(endC)
        print(cyan + "process_pleiades_atmospheric_correction() : " + bold + green + "Correction atmosphérique de l'image initiale" + endC)
        print(endC)

    # Commande OTB - OpticalCalibration
    command = [
        "otbcli_OpticalCalibration",
        "-in", dn_raster_filepath,
        "-level", "toc",
        "-out", output_raster,"uint16",
        "-milli", "true",
        "-clamp", "false",
        "-acqui.gainbias", gainbias_txt_filepath,
        "-atmo.aerosol", aerosol_model,
        "-atmo.oz", str(ozone_cmatm),
        "-atmo.wa", str(water_vapour_gcm2),
        "-atmo.pressure", str(pressure_hpa),
        "-atmo.opt", str(aod_550)
    ]
    if ram_otb > 0:
        command.append("-ram %d")
        command.append(str(ram_otb))

    if debug >= 3:
        print(" ".join(command))

    # Exécution de la commande de correction
    result = subprocess.run(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if result.returncode != 0:
        raise NameError(cyan + "process_pleiades_atmospheric_correction() : " + bold + red + "An error occured during otbcli_OpticalCalibration command. See error message above." + endC)

    return output_raster

###########################################################################################################################################
# FONCTION processImageAtmosphericCorrection()                                                                                            #
###########################################################################################################################################
def processImageAtmosphericCorrection(image_input, image_corrected_output, sensor_type="PLEIADES", band_order=BAND_ORDER, aerosol_model="continental", no_data_value=0, epsg=2154, format_raster="GTiff", extension_raster=".tif", ram_otb=0, path_time_log="", save_results_intermediate=False, overwrite=True):
    """
    # ROLE :
    #     Correction atmospherique d'une image pleiades ou Spot6-7
    #
    # ENTREES DE LA FONCTION :
    #     image_input : l'image d'entrée brute
    #     image_corrected_output : l'image de sortie corrigé
    #     sensor_type : type de capteur satellite, par défaut : "PLEIADES"
    #     band_order : ordre des bandes de l'image d'entrée, par défaut = BAND_ORDER
    #     aerosol_model : type de modele d'aérosol, par défaut : "continental"
    #     no_data_value : Value pixel of no data, par défaut : 0
    #     epsg : EPSG code de projection, par défaut : 2154
    #     format_raster : Format de l'image de sortie, par défaut GTiff (GTiff, HFA...)
    #     extension_raster : extension des fichiers raster de sortie, par defaut = '.tif'
    #     ram_otb : memoire RAM disponible pour les applications OTB, par défaut : 0
    #     path_time_log : le fichier de log de sortie, par défaut : ""
    #     save_results_intermediate : fichiers de sorties intermediaires nettoyees, par defaut = False
    #     overwrite : écrase si un fichier existant a le même nom qu'un fichier de sortie, par defaut à True
    #
    # SORTIES DE LA FONCTION :
    #    N.A.
    #
    """

    # Mise à jour du Log
    starting_event = "processImageAtmosphericCorrection() : Atmospheric correction starting : "
    timeLine(path_time_log,starting_event)

    print(endC)
    print(bold + green + "## START : ATMOSPHERIC CORRECTION" + endC)
    print(endC)

    if debug >= 2:
        print(bold + green + "processImageAtmosphericCorrection() : Variables dans la fonction" + endC)
        print(cyan + "processImageAtmosphericCorrection() : " + endC + "image_input : " + str(image_input) + endC)
        print(cyan + "processImageAtmosphericCorrection() : " + endC + "image_corrected_output : " + str(image_corrected_output) + endC)
        print(cyan + "processImageAtmosphericCorrection() : " + endC + "sensor_type : " + str(sensor_type))
        print(cyan + "processImageAtmosphericCorrection() : " + endC + "band_order : " + str(band_order))
        print(cyan + "processImageAtmosphericCorrection() : " + endC + "aerosol_model : " + str(aerosol_model))
        print(cyan + "processImageAtmosphericCorrection() : " + endC + "no_data_value : " + str(no_data_value))
        print(cyan + "processImageAtmosphericCorrection() : " + endC + "epsg : " + str(epsg))
        print(cyan + "processImageAtmosphericCorrection() : " + endC + "format_raster : " + str(format_raster))
        print(cyan + "processImageAtmosphericCorrection() : " + endC + "extension_raster : " + str(extension_raster) + endC)
        print(cyan + "processImageAtmosphericCorrection() : " + endC + "ram_otb : " + str(ram_otb) + endC)
        print(cyan + "processImageAtmosphericCorrection() : " + endC + "path_time_log : " + str(path_time_log) + endC)
        print(cyan + "processImageAtmosphericCorrection() : " + endC + "save_results_intermediate : " + str(save_results_intermediate) + endC)
        print(cyan + "processImageAtmosphericCorrection() : " + endC + "overwrite : " + str(overwrite) + endC)

    # Verification si le fichier de sortie existe déjà
    # Si un fichier de sortie avec le même nom existe déjà, et si l'option ecrasement est à false, alors passe le traitement
    check = os.path.isfile(image_corrected_output)
    if check and not overwrite:
        print(bold + yellow +  "processImageAtmosphericCorrection() : " + endC + "Correction image by atmospheric data for %s already done : no actualisation" % (image_input) + endC)
    # Si non, ou si la fonction ecrasement est désative, alors on le calcule
    else:
        if check:
            try: # Suppression de l'éventuel fichier existant
                removeFile(image_corrected_output)
            except Exception:
                pass # Si le fichier ne peut pas être supprimé, on suppose qu'il n'existe pas et on passe à la suite

        # Start Correction
        print(bold + green +  "processImageAtmosphericCorrection() : " + endC + "Correction image by atmospheric data for image : %s" %(image_input) + endC)

        while switch(str(sensor_type)):
            if case("SPOT6_7"):
                process_spot6_atmospheric_correction(image_input, image_corrected_output, aerosol_model=aerosol_model, ram_otb=ram_otb)
                break
            if case("PLEIADES"):
                process_pleiades_atmospheric_correction(image_input, image_corrected_output, aerosol_model=aerosol_model, ram_otb=ram_otb)
                break
            print(cyan +  "processImageAtmosphericCorrection() : " + bold + yello + "No type sensor find : %s end process!" %(sensor_type) + endC)
            break

    print(endC)
    print(bold + green + "## END : ATMOSPHERIC CORRECTION" + endC)
    print(endC)

    # Mise à jour du Log
    ending_event = "processImageAtmosphericCorrection() : Atmospheric correction ending : "
    timeLine(path_time_log,ending_event)

    return

###########################################################################################################################################
# MISE EN PLACE DU PARSER                                                                                                                 #
###########################################################################################################################################

# Code executé seulement dans le cas ou le script est lancé depuis une ligne de commande
# Il n'est pas executé lors d'un import ImageCorrectionAtmospheric.py
# Exemple de lancement en ligne de commande:
# python -m ImageCorrectionAtmospheric -i /mnt/RAM_disk/image_pleiades_input.tif -o /mnt/RAM_disk/image_corrected_output.tif -st PLEIADES
# python _m ImageCorrectionAtmospheric -i /mnt/RAM_disk/image_spot6_input.tif -o /mnt/RAM_disk/image_corrected_output.tif -st SPOT6_7

def main(gui=False):

    # Définition des différents paramètres du parser
    parser = argparse.ArgumentParser(formatter_class=argparse.RawTextHelpFormatter,  prog="ImageCorrectionAtmospheric", description="\
    Info : Correction atmospherique d'une image  \n\
    Documentation : https://orfeo-toolbox.org/CookBook/Applications/app_OpticalCalibration.html \n\
    Objectif : Atmospheric Correction for image raster. \n\
    Example : python ImageCorrectionAtmospheric.py -i /mnt/RAM_disk/image_input.tif \n\
                                     -o /mnt/RAM_disk/image_corrected_output.tif \n\
                                     -st PLEIADES\n\
                                     -log /mnt/RAM_disk/fichierTestLog.txt")

    parser.add_argument('-i','--image_input',default="",help="Image input to treat", type=str, required=True)
    parser.add_argument('-o','--image_output',default="",help="Corrected atmospheric image output.", type=str, required=True)
    parser.add_argument('-st','--sensor_type', default="PLEIADES", help="Type of satellite sensor in liste ['SPOT6_7', 'PLEIADES'] By default : 'PLEIADES'.", type=str, required=False)
    parser.add_argument('-chao','--channel_order',nargs="+", default=['B2', 'B1', 'B0', 'B3'],help="Type of multispectral image : spot6_7 or pleiade. By default : ['B2', 'B1', 'B0', 'B3']",type=str,required=False)
    parser.add_argument('-am','--aerosol_model', default="continental", help="Type of  aerosol model in liste ['noaersol', 'continental', 'maritime', 'urban', 'desertic'] By default : 'continental'.", type=str, required=False)
    parser.add_argument('-ndv','--no_data_value', default=0, help="Option : Value of the pixel no data. By default : 0.", type=int, required=False)
    parser.add_argument('-epsg','--epsg', default=2154,help="EPSG code projection.", type=int, required=False)
    parser.add_argument('-raf','--format_raster', default="GTiff", help="Option : Format output image, by default : GTiff (GTiff, HFA...).", type=str, required=False)
    parser.add_argument('-rae','--extension_raster', default=".tif", help="Option : Extension file for image raster. By default : '.tif'.", type=str, required=False)
    parser.add_argument('-ram','--ram_otb',default=0,help="Ram available for processing otb applications (in MB)", type=int, required=False)
    parser.add_argument('-log','--path_time_log',default="",help="Name of log", type=str, required=False)
    parser.add_argument('-sav','--save_results_inter',action='store_true',default=False,help="Save or delete intermediate result after the process. By default, False", required=False)
    parser.add_argument('-now','--overwrite',action='store_false',default=True,help="Overwrite files with same names. By default, True", required=False)
    parser.add_argument('-debug','--debug',default=3,help="Option : Value of level debug trace, default : 3 ",type=int, required=False)
    args = displayIHM(gui, parser)

    # RECUPERATION DES ARGUMENTS

    # Récupération de l'image d'entrée
    if args.image_input != None:
        image_input = args.image_input
        if not os.path.isfile(image_input):
            raise NameError (cyan + "ImageCorrectionAtmospheric : " + bold + red  + "File %s not existe!" %(image_input) + endC)

    # Récupération des fichiers masque de sortie
    if args.image_output != None:
        image_output=args.image_output

    # Paramètre type de satellite
    if args.sensor_type != None:
        sensor_type = args.sensor_type.upper()
        if sensor_type not in SENSORS_TYPE :
            raise NameError (cyan + "ImageCorrectionAtmospheric : " + bold + red  + "Sensor  %s not in list sensors!" %(sensor_type) + endC)

    # Parametres ordre des bande de l'image d'entrée
    if args.channel_order != None:
        channel_order = args.channel_order

    # Paramètre type d'aérosol
    if args.aerosol_model != None:
        aerosol_model = args.aerosol_model.lower()
        if aerosol_model not in AEROSOL_MODEL :
            raise NameError (cyan + "ImageCorrectionAtmospheric : " + bold + red  + "aerosol %s not in list aerosol model!" %(aerosol_model) + endC)

    # Parametres de valeur du nodata des fichiers de sortie
    if args.no_data_value!= None:
        no_data_value = args.no_data_value

    # Récupération du code EPSG de la projection du shapefile trait de côte
    if args.epsg != None :
        epsg = args.epsg

    # Paramètre format des images de sortie
    if args.format_raster != None:
        format_raster = args.format_raster

    # Paramètre de l'extension des images rasters
    if args.extension_raster != None:
        extension_raster = args.extension_raster

    # Récupération du parametre ram
    if args.ram_otb != None:
        ram_otb = args.ram_otb

    # Récupération du nom du fichier log
    if args.path_time_log != None:
        path_time_log = args.path_time_log

    # Récupération de l'option de sauvegarde des fichiers temporaires
    if args.save_results_inter != None:
        save_results_intermediate = args.save_results_inter

    # Récupération de l'option écrasement
    if args.overwrite!= None:
        overwrite = args.overwrite

    # Récupération de l'option niveau de debug
    if args.debug!= None:
        global debug
        debug = args.debug

    if debug >= 3:
        print(bold + green + "ImageCorrectionAtmospheric : Variables dans le parser" + endC)
        print(cyan + "ImageCorrectionAtmospheric : " + endC + "image_input : " + str(image_input) + endC)
        print(cyan + "ImageCorrectionAtmospheric : " + endC + "image_output : " + str(image_output) + endC)
        print(cyan + "ImageCorrectionAtmospheric : " + endC + "sensor_type : " + str(sensor_type) + endC)
        print(cyan + "ImageCorrectionAtmospheric : " + endC + "channel_order : " + str(channel_order) + endC)
        print(cyan + "ImageCorrectionAtmospheric : " + endC + "aerosol_model : " + str(aerosol_model) + endC)
        print(cyan + "ImageCorrectionAtmospheric : " + endC + "no_data_value : " + str(no_data_value) + endC)
        print(cyan + "ImageCorrectionAtmospheric : " + endC + "epsg : " + str(epsg) + endC)
        print(cyan + "ImageCorrectionAtmospheric : " + endC + "format_raster : " + str(format_raster) + endC)
        print(cyan + "ImageCorrectionAtmospheric : " + endC + "extension_raster : " + str(extension_raster) + endC)
        print(cyan + "ImageCorrectionAtmospheric : " + endC + "ram_otb : " + str(ram_otb) + endC)
        print(cyan + "ImageCorrectionAtmospheric : " + endC + "path_time_log : " + str(path_time_log) + endC)
        print(cyan + "ImageCorrectionAtmospheric : " + endC + "save_results_inter : " + str(save_results_intermediate) + endC)
        print(cyan + "ImageCorrectionAtmospheric : " + endC + "overwrite : " + str(overwrite) + endC)
        print(cyan + "ImageCorrectionAtmospheric : " + endC + "debug : " + str(debug) + endC)

    # EXECUTION DE LA FONCTION
    # Si les dossiers de sortie n'existent pas, on les crées
    repertory_output = os.path.dirname(image_output)
    if not os.path.isdir(repertory_output):
        os.makedirs(repertory_output)

    # Execution de la fonction pour une image
    processImageAtmosphericCorrection(image_input, image_output, sensor_type, channel_order, aerosol_model, no_data_value, epsg, format_raster, extension_raster, ram_otb, path_time_log, save_results_intermediate, overwrite)

# ================================================

if __name__ == '__main__':
  main(gui=False)
